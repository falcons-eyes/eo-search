"""Dense embedding model wrapper.

Local (default): sentence-transformers in this process (CPU by default, EMBED_DEVICE=cuda for batch ingest).
Remote: when EMBED_URL is set (2026-12-20), vectors come from a remote embedding service
(POST {EMBED_URL}/v1/embeddings, Bearer EMBED_API_KEY, same model and library versions, fp32), and no
model is loaded here. Remote failures raise; the index's dense leg already falls back to full-text.
"""

from __future__ import annotations

import base64
import logging
import os
import threading
import time

import numpy as np

log = logging.getLogger(__name__)

# One query is small and a search waits for it: fail fast so full-text answers instead.
QUERY_TIMEOUT = float(os.environ.get("EMBED_QUERY_TIMEOUT", "5"))
# Bulk (ingest) batches can wait longer.
BULK_TIMEOUT = float(os.environ.get("EMBED_TIMEOUT", "120"))
REMOTE_BATCH = int(os.environ.get("EMBED_REMOTE_BATCH", "64"))


class RemoteClient:
    """Small sync client for the office embedding service (shared by Embedder and Reranker)."""

    def __init__(self, url: str, api_key: str):
        import httpx

        self.url = url.rstrip("/")
        self._http = httpx.Client(headers={"Authorization": f"Bearer {api_key}"},
                                  limits=httpx.Limits(max_connections=16, max_keepalive_connections=8))
        self._httpx = httpx

    def post(self, path: str, body: dict, timeout: float, retries: int = 1) -> dict:
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                r = self._http.post(self.url + path, json=body, timeout=timeout)
                if r.status_code >= 500 and attempt < retries:
                    last = RuntimeError(f"embedding service HTTP {r.status_code}")
                    time.sleep(0.3 * (attempt + 1))
                    continue
                if r.status_code != 200:
                    raise RuntimeError(f"embedding service HTTP {r.status_code}")
                return r.json()
            except (self._httpx.TransportError, self._httpx.TimeoutException) as e:
                last = e
                if attempt < retries:
                    time.sleep(0.3 * (attempt + 1))
        raise RuntimeError(f"embedding service unreachable ({type(last).__name__})") from last


def remote_client() -> RemoteClient | None:
    url = os.environ.get("EMBED_URL", "").strip()
    if not url:
        return None
    key = os.environ.get("EMBED_API_KEY", "").strip()
    if not key:
        raise RuntimeError("EMBED_URL is set but EMBED_API_KEY is empty")
    return RemoteClient(url, key)


class Embedder:
    def __init__(self, model_name: str, max_len: int = 512, threads: int = 0):
        self.model_name = model_name
        self.max_len = max_len
        self.remote = remote_client()
        if self.remote is not None:
            self.model = None
            self.dim = self._remote_dim()
            log.info("embeddings: remote %s (%s, dim %d)", self.remote.url, model_name, self.dim)
        else:
            import torch
            from sentence_transformers import SentenceTransformer

            if threads > 0:
                torch.set_num_threads(threads)
            self.model = SentenceTransformer(model_name, device=os.environ.get("EMBED_DEVICE", "cpu"))
            self.model.max_seq_length = max_len
            get_dim = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
            self.dim = int(get_dim())
        self._lock = threading.Lock()
        self._queries = QueryBatcher(lambda texts: self._encode_now(texts, len(texts), QUERY_TIMEOUT), max_batch=16)

    def _remote_dim(self) -> int:
        """Ask the service once; if it is down at start-up, use EMBED_DIM (1024 = bge-m3) and go on,
        so the app still starts (dense search recovers by itself when the service is back)."""
        try:
            return int(self._remote_encode(["dim"], QUERY_TIMEOUT).shape[1])
        except Exception as e:  # noqa: BLE001
            dim = int(os.environ.get("EMBED_DIM", "1024"))
            log.warning("embedding service not reachable at start (%s); assuming dim %d", type(e).__name__, dim)
            return dim

    def _remote_encode(self, texts: list[str], timeout: float) -> np.ndarray:
        out = []
        for i in range(0, len(texts), REMOTE_BATCH):
            part = texts[i:i + REMOTE_BATCH]
            d = self.remote.post("/v1/embeddings", {"model": self.model_name, "input": part,
                                                    "max_len": self.max_len, "encoding_format": "base64"}, timeout)
            rows = sorted(d["data"], key=lambda r: r["index"])
            if len(rows) != len(part):
                raise RuntimeError(f"embedding service returned {len(rows)} vectors for {len(part)} texts")
            out.extend(np.frombuffer(base64.b64decode(r["embedding"]), dtype="<f4") for r in rows)
        return np.stack(out).astype(np.float32, copy=False)

    def _encode_now(self, texts: list[str], batch_size: int, timeout: float) -> np.ndarray:
        if self.remote is not None:
            return self._remote_encode(list(texts), timeout)
        with self._lock:
            vecs = self.model.encode(
                texts,
                batch_size=batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        return np.asarray(vecs, dtype=np.float32)

    def encode_query(self, text: str) -> np.ndarray:
        """One query vector; concurrent calls are batched into one forward pass."""
        return self._queries.encode_one(text)

    def encode(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        return self._encode_now(texts, batch_size, BULK_TIMEOUT)


class QueryBatcher:
    """Encodes concurrent single queries together (leader/follower, no extra thread).

    On CPU a forward pass of a large model is bound by reading the weights, so one batch
    of 8 short queries costs about as much as one query. Each caller queues its text; the
    caller that gets the lock encodes everything queued (up to max_batch) and hands each
    waiter its vector. A failure is passed to every caller in that batch.
    """

    def __init__(self, encode, max_batch: int = 16):
        import concurrent.futures

        self._Future = concurrent.futures.Future
        self._wait = concurrent.futures.wait
        self._encode = encode
        self.max_batch = max(1, max_batch)
        self._run = threading.Lock()
        self._q = threading.Lock()
        self._pending: list = []
        self.batches = 0
        self.items = 0

    def encode_one(self, text: str) -> np.ndarray:
        fut = self._Future()
        with self._q:
            self._pending.append((text, fut))
        while not fut.done():
            if not self._run.acquire(timeout=0.05):
                continue
            try:
                with self._q:
                    batch = self._pending[: self.max_batch]
                    del self._pending[: self.max_batch]
                if batch:
                    self._encode_batch(batch)
            finally:
                self._run.release()
            if not batch:
                # Another leader took our text; it settles every future it takes.
                self._wait([fut], timeout=0.05)
        return fut.result()

    def _encode_batch(self, batch: list) -> None:
        """Encode one batch and settle every future in it, whatever happens."""
        try:
            vecs = self._encode([t for t, _ in batch])
            vecs = list(vecs)
            if len(vecs) != len(batch):
                raise RuntimeError(f"encoder returned {len(vecs)} vectors for {len(batch)} queries")
            self.batches += 1
            self.items += len(batch)
            for (_, f), v in zip(batch, vecs, strict=True):
                f.set_result(v)
        except BaseException as e:  # noqa: BLE001 - delivered to every waiter, then re-raised if fatal
            for _, f in batch:
                if not f.done():
                    f.set_exception(e if isinstance(e, Exception) else RuntimeError("query encoding interrupted"))
            if not isinstance(e, Exception):
                raise

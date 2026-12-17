"""Dense embedding model wrapper (sentence-transformers; CPU by default, EMBED_DEVICE=cuda for batch ingest)."""

from __future__ import annotations

import os
import threading

import numpy as np


class Embedder:
    def __init__(self, model_name: str, max_len: int = 512, threads: int = 0):
        import torch
        from sentence_transformers import SentenceTransformer

        if threads > 0:
            torch.set_num_threads(threads)
        self.model_name = model_name
        self.model = SentenceTransformer(model_name, device=os.environ.get("EMBED_DEVICE", "cpu"))
        self.model.max_seq_length = max_len
        get_dim = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
        self.dim = int(get_dim())
        self._lock = threading.Lock()
        self._queries = QueryBatcher(lambda texts: self.encode(texts, batch_size=len(texts)), max_batch=16)

    def encode_query(self, text: str) -> np.ndarray:
        """One query vector; concurrent calls are batched into one forward pass."""
        return self._queries.encode_one(text)

    def encode(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        with self._lock:
            vecs = self.model.encode(
                texts,
                batch_size=batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        return np.asarray(vecs, dtype=np.float32)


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

"""Optional cross-encoder reranker (sentence-transformers CrossEncoder, CPU).

Only loaded when RERANK=true. When EMBED_URL is set (2026-12-20) the scores come from the remote
embedding service (POST {EMBED_URL}/v1/rerank, same model, same CrossEncoder.predict output)
and no model is loaded here. On a CPU-only host a large multilingual reranker adds
seconds per query, so it is off by default; see server/README.md for measurements.
"""

from __future__ import annotations

import os
import threading

import numpy as np

# Characters of chunk text sent to the reranker; the tokenizer truncates to max_len anyway.
DOC_CHARS = 700


RERANK_TIMEOUT = float(os.environ.get("RERANK_TIMEOUT", "8"))


class Reranker:
    def __init__(self, model_name: str, max_len: int = 320, threads: int = 0):
        from .embed import remote_client

        self.model_name = model_name
        self.max_len = max_len
        self._lock = threading.Lock()
        self.remote = remote_client()
        if self.remote is not None:
            self.model = None
            return
        import torch
        from sentence_transformers import CrossEncoder

        if threads > 0:
            torch.set_num_threads(threads)
        self.model_name = model_name
        self.model = CrossEncoder(model_name, max_length=max_len, device=os.environ.get("EMBED_DEVICE", "cpu"))
        self._lock = threading.Lock()

    def score(self, query: str, docs: list[str], batch_size: int = 16) -> np.ndarray:
        """Relevance scores, one per doc (higher is better; scale depends on the model)."""
        if not docs:
            return np.zeros(0, dtype=np.float32)
        if self.remote is not None:
            d = self.remote.post("/v1/rerank", {"model": self.model_name, "query": query,
                                                "documents": [x[:DOC_CHARS] for x in docs],
                                                "max_len": self.max_len}, RERANK_TIMEOUT)
            rows = sorted(d["results"], key=lambda x: x["index"])
            if len(rows) != len(docs):
                raise RuntimeError(f"rerank service returned {len(rows)} scores for {len(docs)} docs")
            return np.asarray([x["relevance_score"] for x in rows], dtype=np.float32)
        pairs = [(query, d[:DOC_CHARS]) for d in docs]
        with self._lock:
            out = self.model.predict(pairs, batch_size=batch_size, show_progress_bar=False, convert_to_numpy=True)
        return np.asarray(out, dtype=np.float32).reshape(-1)

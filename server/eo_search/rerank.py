"""Optional cross-encoder reranker (sentence-transformers CrossEncoder, CPU).

Only loaded when RERANK=true. On a CPU-only host a large multilingual reranker adds
seconds per query, so it is off by default; see server/README.md for measurements.
"""

from __future__ import annotations

import os
import threading

import numpy as np

# Characters of chunk text sent to the reranker; the tokenizer truncates to max_len anyway.
DOC_CHARS = 700


class Reranker:
    def __init__(self, model_name: str, max_len: int = 320, threads: int = 0):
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
        pairs = [(query, d[:DOC_CHARS]) for d in docs]
        with self._lock:
            out = self.model.predict(pairs, batch_size=batch_size, show_progress_bar=False, convert_to_numpy=True)
        return np.asarray(out, dtype=np.float32).reshape(-1)

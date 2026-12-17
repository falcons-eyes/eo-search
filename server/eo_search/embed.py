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

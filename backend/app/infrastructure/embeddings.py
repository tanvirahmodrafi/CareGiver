"""Text embeddings for semantic search.

Anthropic does not offer an embeddings endpoint, so we run BAAI/bge-small-en-v1.5 locally through
fastembed (ONNX, CPU, 384-d): no second API key, no per-call cost, documents never leave the box.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading

import numpy as np

from app.core.config import get_settings

log = logging.getLogger(__name__)
_model = None
_lock = threading.Lock()
MAX_CHARS = 2000


def _hash_embed(texts: list[str], dim: int) -> list[list[float]]:
    out = []
    for t in texts:
        v = np.zeros(dim, dtype=np.float32)
        for tok in re.findall(r"[a-z0-9]+", t.lower()):
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            v[h % dim] += 1.0 if (h >> 8) % 2 else -1.0
        n = np.linalg.norm(v)
        out.append((v / n if n else v).tolist())
    return out


def embed(texts: list[str], query: bool = False) -> list[list[float]] | None:
    s = get_settings()
    if not s.embeddings_enabled or not texts:
        return None
    texts = [(t or "")[:MAX_CHARS] for t in texts]
    if s.embedding_backend == "hash":
        return _hash_embed(texts, s.embedding_dim)
    global _model
    try:
        with _lock:
            if _model is None:
                from fastembed import TextEmbedding
                _model = TextEmbedding(model_name=s.embedding_model)
        if query:
            vecs = list(_model.query_embed(texts))
        else:
            vecs = list(_model.passage_embed(texts, batch_size=32))
        return [v.tolist() for v in vecs]
    except Exception:
        log.exception("Embedding failed; semantic search will skip these pages")
        return None

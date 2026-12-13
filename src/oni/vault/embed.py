"""Local embedding backends for Vault search. No network, no per-query cost.

`MiniLMEmbedder` uses sentence-transformers (the optional ``semantic`` extra) and loads
lazily. If the package or model is unavailable, search degrades to BM25-only instead of
failing, exactly like v1.
"""

from __future__ import annotations

import logging
from typing import Protocol

import numpy as np

log = logging.getLogger(__name__)

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


class Embedder(Protocol):
    """Anything that can turn texts into L2-normalised float32 vectors."""

    @property
    def loaded(self) -> bool: ...

    def encode(self, texts: list[str]) -> np.ndarray: ...


class NullEmbedder:
    """No dense retrieval: forces BM25-only search."""

    loaded = False

    def encode(self, texts: list[str]) -> np.ndarray:
        raise RuntimeError("no embedder configured")


class MiniLMEmbedder:
    """all-MiniLM-L6-v2 via sentence-transformers, loaded on first use."""

    def __init__(self, model_name: str = MODEL_NAME) -> None:
        self._model_name = model_name
        self._model = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer  # optional dependency

            self._model = SentenceTransformer(self._model_name)
        return self._model

    def encode(self, texts: list[str]) -> np.ndarray:
        return np.asarray(
            self._load().encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False),
            dtype=np.float32,
        )


def default_embedder() -> Embedder:
    """MiniLM if sentence-transformers is installed, else the null embedder (BM25-only)."""
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        log.info("sentence-transformers not installed: Vault search is BM25-only")
        return NullEmbedder()
    return MiniLMEmbedder()

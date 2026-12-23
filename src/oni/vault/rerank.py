"""Cross-encoder reranking for Vault search. Local, no network after the first download, no per-query cost.

A bi-encoder (the embedding model) compares a question and a passage as two separate vectors, which is fast
but coarse. A cross-encoder reads the question and the passage TOGETHER and outputs a relevance score, which
is much sharper and, unlike BM25 or cosine similarity, comparable across queries: a low top score means
"nothing here answers this". It is too slow to run over the whole Vault, so it only re-scores the ~10
candidates the hybrid ranker already found.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

import numpy as np

from oni.vault.embed import from_disk

log = logging.getLogger(__name__)

RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"  # 22M parameters, ~25 ms for 10 passages


class Reranker(Protocol):
    @property
    def loaded(self) -> bool: ...

    def score(self, query: str, passages: list[str]) -> np.ndarray:
        """One relevance score per passage (higher = more relevant; raw logits, comparable across queries)."""


class NullReranker:
    """No reranking: search keeps the hybrid order."""

    loaded = False

    def score(self, query: str, passages: list[str]) -> np.ndarray:
        raise RuntimeError("no reranker configured")


class CrossEncoderReranker:
    """A sentence-transformers CrossEncoder, loaded on first use."""

    def __init__(self, model_name: str = RERANK_MODEL, max_length: int = 384, passage_chars: int = 700) -> None:
        self._model_name, self._max_length, self._passage_chars = model_name, max_length, passage_chars
        self._model: Any = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        if self._model is None:
            from sentence_transformers import (
                CrossEncoder,  # optional dependency (the `semantic` extra)
            )

            self._model = from_disk(CrossEncoder, self._model_name, max_length=self._max_length)

    def score(self, query: str, passages: list[str]) -> np.ndarray:
        self.load()
        pairs = [(query, p[: self._passage_chars]) for p in passages]
        return np.asarray(self._model.predict(pairs, batch_size=32, show_progress_bar=False), dtype=np.float32)


def default_reranker() -> Reranker:
    """The MiniLM cross-encoder if sentence-transformers is installed and ONI_VAULT_RERANK is not 'off'."""
    import os

    if os.environ.get("ONI_VAULT_RERANK", "on").strip().lower() == "off":
        return NullReranker()
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        return NullReranker()
    return CrossEncoderReranker()

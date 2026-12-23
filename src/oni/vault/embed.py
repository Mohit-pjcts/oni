"""Local embedding backends for Vault search. No network, no per-query cost.

`SentenceEmbedder` uses sentence-transformers (the optional ``semantic`` extra) and loads
lazily. If the package or model is unavailable, search degrades to BM25-only instead of
failing, exactly like v1.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

log = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-small-en-v1.5"  # measured best of six on the real Vault (STEPS 22); MiniLM was the v1 default
LEGACY_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    """Anything that can turn texts into L2-normalised float32 vectors."""

    @property
    def loaded(self) -> bool: ...

    def encode(self, texts: list[str]) -> np.ndarray: ...


def from_disk(make: Callable[..., Any], name: str, **options: Any) -> Any:
    """Load a model that is on this Mac without asking Hugging Face about it; one that is not there is downloaded.

    Left alone, the library asks the site several things at every start, and a connection that hung held up the first Vault
    search for two minutes (seen live)."""
    try:
        return make(name, local_files_only=True, **options)
    except (OSError, ValueError):  # not here, or only in part
        log.info("%s is not on this Mac yet: downloading it", name)
        return make(name, **options)


class NullEmbedder:
    """No dense retrieval: forces BM25-only search."""

    loaded = False

    def encode(self, texts: list[str]) -> np.ndarray:
        raise RuntimeError("no embedder configured")


class SentenceEmbedder:
    """Any sentence-transformers model, loaded on first use, with optional query/document prefixes.

    Retrieval models are trained with asymmetric prompts (bge: a query instruction; e5: ``query: `` /
    ``passage: ``), so queries and documents are encoded separately: ``encode`` for documents,
    ``encode_query`` for queries. The embedding cache is keyed by chunk text only, so give each model its own cache file."""

    def __init__(self, model_name: str = MODEL_NAME, query_prefix: str = "", doc_prefix: str = "",
                 max_seq_length: int | None = None) -> None:
        self._model_name = model_name
        self.slug = model_name.rsplit("/", 1)[-1].lower()  # names the cache file: one per model
        self.query_prefix, self.doc_prefix = query_prefix, doc_prefix
        self.max_seq_length = max_seq_length
        self._model: Any = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer  # optional dependency

            self._model = from_disk(SentenceTransformer, self._model_name)
            if self.max_seq_length:
                self._model.max_seq_length = self.max_seq_length
        return self._model

    def load(self) -> None:
        """Load the model now (the server does this in the background at startup so the first search is not slow)."""
        self._load()

    def _encode(self, texts: list[str]) -> np.ndarray:
        return np.asarray(
            self._load().encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False),
            dtype=np.float32,
        )

    def encode(self, texts: list[str]) -> np.ndarray:
        """Documents (chunks)."""
        return self._encode([self.doc_prefix + t for t in texts] if self.doc_prefix else texts)

    def encode_query(self, texts: list[str]) -> np.ndarray:
        return self._encode([self.query_prefix + t for t in texts] if self.query_prefix else texts)




def default_embedder() -> Embedder:
    """bge-small if sentence-transformers is installed, else the null embedder (BM25-only).

    ``ONI_VAULT_EMBEDDER=minilm`` selects the old MiniLM model."""
    import os

    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        log.info("sentence-transformers not installed: Vault search is BM25-only")
        return NullEmbedder()
    if os.environ.get("ONI_VAULT_EMBEDDER", "").strip().lower() == "minilm":
        return SentenceEmbedder(LEGACY_MODEL_NAME)
    return SentenceEmbedder(MODEL_NAME, query_prefix=BGE_QUERY_PREFIX, max_seq_length=256)

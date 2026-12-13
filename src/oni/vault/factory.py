"""The Vault with its full local search stack (embedder + reranker), as the tool server and evals build it."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from oni.vault.core import Vault
from oni.vault.embed import default_embedder
from oni.vault.rerank import default_reranker


def build_search_vault(root: Path, data_path: Callable[[str], Path]) -> Vault:
    """A Vault using the default embedder and reranker. The embedding cache is named after the model, so
    changing ``ONI_VAULT_EMBEDDER`` re-embeds into a new file instead of mixing vector spaces."""
    embedder = default_embedder()
    slug = getattr(embedder, "slug", None)
    cache = data_path(f"vault_embeddings-{slug}.npz") if slug else None
    return Vault(root, cache_path=cache, embedder=embedder, reranker=default_reranker())

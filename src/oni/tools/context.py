"""Shared dependencies for oni-tools. Built once per server process."""

from __future__ import annotations

from dataclasses import dataclass, field

from oni.config import Settings, get_settings
from oni.media import MediaLibrary
from oni.notify import Notifier
from oni.spend import Ledger
from oni.vault import Vault
from oni.vault.embed import default_embedder


@dataclass
class ToolContext:
    settings: Settings
    vault: Vault
    media: MediaLibrary
    ledger: Ledger
    notifier: Notifier
    extras: dict = field(default_factory=dict)  # test seams (fake HTTP clients, runners)

    @classmethod
    def build(cls, settings: Settings | None = None) -> ToolContext:
        s = settings or get_settings()
        return cls(
            settings=s,
            vault=Vault(s.vault_dir, cache_path=s.db_path("vault_embeddings.npz"), embedder=default_embedder()),
            media=MediaLibrary(s.media_dir),
            ledger=Ledger(),
            notifier=Notifier(s),
        )

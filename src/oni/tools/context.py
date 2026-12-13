"""Shared dependencies for oni-tools. Built once per server process."""

from __future__ import annotations

from dataclasses import dataclass, field

from oni.config import Settings, get_settings
from oni.media import MediaLibrary
from oni.notify import Notifier
from oni.spend import Ledger
from oni.vault import Vault
from oni.vault.factory import build_search_vault
from oni.vault.usage_log import UsageLog


@dataclass
class ToolContext:
    settings: Settings
    vault: Vault
    media: MediaLibrary
    ledger: Ledger
    notifier: Notifier
    extras: dict = field(default_factory=dict)  # test seams (fake HTTP clients, runners)
    usage: UsageLog | None = None  # which note each search led to (evals/mine_usage_log.py); None in tests

    @classmethod
    def build(cls, settings: Settings | None = None) -> ToolContext:
        s = settings or get_settings()
        return cls(
            settings=s,
            vault=build_search_vault(s.vault_dir, s.db_path),
            media=MediaLibrary(s.media_dir),
            ledger=Ledger(),
            notifier=Notifier(s),
            usage=UsageLog(s.db_path("vault_usage.sqlite")),
        )

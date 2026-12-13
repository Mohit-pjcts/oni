"""The memory review queue (v1 Phase 7B, kept as an approval queue: PLAN/CLAUDE.md "no durable write
without Mohit's approval").

Candidates proposed by :mod:`oni.memory_review` land in ``pending_facts``. Nothing reaches long-term
memory until Mohit approves a card; approval then writes the fact into the Vault (the single long-term
store in v2, vs. v1's separate facts table) through :meth:`Vault.writeback`, which dates it, cites the
source and logs it. Declined candidates are remembered so the same fact is never proposed twice.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

from oni.config import get_settings
from oni.db import connect
from oni.vault.core import INBOX_TITLE, Vault

SCHEMA = """
CREATE TABLE IF NOT EXISTS pending_facts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    content    TEXT NOT NULL,
    key        TEXT NOT NULL UNIQUE,
    thread_id  TEXT,
    status     TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','declined')),
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE TABLE IF NOT EXISTS review_cursor (
    thread_id TEXT PRIMARY KEY,
    scanned   INTEGER NOT NULL
);
"""


def _key(content: str) -> str:
    return " ".join(content.lower().split()).strip(" .")


@dataclass
class PendingFact:
    id: int
    content: str
    thread_id: str | None
    status: str
    created_at: float

    def to_dict(self) -> dict:
        return asdict(self)


class FactQueue:
    def __init__(self, path=None) -> None:
        self._db = connect(path or get_settings().db_path("facts.sqlite"))
        self._db.executescript(SCHEMA)

    def propose(self, content: str, thread_id: str | None = None) -> PendingFact | None:
        """Queue a candidate. Returns None if the same fact was ever proposed before (any status)."""
        content = " ".join(content.split())
        if not content or len(content) > 400:
            return None
        key = _key(content)
        if self._db.execute("SELECT 1 FROM pending_facts WHERE key=?", (key,)).fetchone():
            return None
        cur = self._db.execute(
            "INSERT INTO pending_facts(content, key, thread_id, created_at) VALUES (?,?,?,?)",
            (content, key, thread_id, time.time()),
        )
        return self.get(int(cur.lastrowid))

    def get(self, fact_id: int) -> PendingFact | None:
        r = self._db.execute(
            "SELECT id, content, thread_id, status, created_at FROM pending_facts WHERE id=?", (fact_id,)
        ).fetchone()
        return PendingFact(**dict(r)) if r else None

    def pending(self) -> list[PendingFact]:
        rows = self._db.execute(
            "SELECT id, content, thread_id, status, created_at FROM pending_facts WHERE status='pending' ORDER BY id"
        ).fetchall()
        return [PendingFact(**dict(r)) for r in rows]

    def approve(self, fact_id: int, vault: Vault, note: str = INBOX_TITLE) -> str:
        """Write an approved candidate into the Vault. Only a human action calls this."""
        fact = self.get(fact_id)
        if fact is None or fact.status != "pending":
            raise LookupError("no such pending fact")
        message = vault.writeback(fact.content, "memory review (approved by Mohit)", note)
        self._db.execute("UPDATE pending_facts SET status='approved', decided_at=? WHERE id=?", (time.time(), fact_id))
        return message

    def decline(self, fact_id: int) -> bool:
        fact = self.get(fact_id)
        if fact is None or fact.status != "pending":
            return False
        self._db.execute("UPDATE pending_facts SET status='declined', decided_at=? WHERE id=?", (time.time(), fact_id))
        return True

    def cursor(self, thread_id: str) -> int:
        r = self._db.execute("SELECT scanned FROM review_cursor WHERE thread_id=?", (thread_id,)).fetchone()
        return int(r["scanned"]) if r else 0

    def set_cursor(self, thread_id: str, scanned: int) -> None:
        self._db.execute(
            "INSERT INTO review_cursor(thread_id, scanned) VALUES (?,?) "
            "ON CONFLICT(thread_id) DO UPDATE SET scanned=excluded.scanned",
            (thread_id, scanned),
        )

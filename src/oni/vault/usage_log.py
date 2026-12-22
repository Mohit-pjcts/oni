"""Local record of how the Vault is really used: which search ran, what it returned, which note was read next.

This is the labelled data a search tuner needs and v1 could only reconstruct from checkpoints (STEPS 23): a
``search_vault`` followed shortly by a ``read_vault_note`` of a note that was in the results means "the model
judged that note the answer". Lives in the data dir (``~/.oni/``), never in the repo or the Vault, because queries
are personal. Best effort by design: logging must never change or fail a search.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

from oni.db import Db, connect

log = logging.getLogger("oni.vault.usage")

SCHEMA = """
CREATE TABLE IF NOT EXISTS vault_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('search', 'read')),
    query TEXT NOT NULL DEFAULT '',
    also TEXT NOT NULL DEFAULT '[]',
    results TEXT NOT NULL DEFAULT '[]',   -- ranked relative paths returned by a search
    confident INTEGER,                     -- 0 when the search reported LOW CONFIDENCE
    path TEXT NOT NULL DEFAULT ''          -- the note a read resolved to
);
"""
PAIR_WINDOW_S = 600.0  # a read counts as following a search if it came within 10 minutes
HOUSEKEEPING = ("Agent Profile", "System/Profile.md", "System/Guide.md")  # standing notes Oni loads every session: reading one says nothing about a search


class UsageLog:
    def __init__(self, db_path: Path, clock: Callable[[], float] = time.time) -> None:
        self._db: Db = connect(db_path)
        self._db.executescript(SCHEMA)
        self._clock = clock

    def record_search(self, query: str, also: list[str] | None, results: list[str], confident: bool) -> None:
        self._safe("search", query, json.dumps(also or []), json.dumps(results), int(confident), "")

    def record_read(self, path: str, query: str = "") -> None:
        self._safe("read", query, "[]", "[]", None, path)

    def _safe(self, *row: object) -> None:
        try:
            self._db.execute(
                "INSERT INTO vault_events(ts, kind, query, also, results, confident, path) VALUES (?,?,?,?,?,?,?)",
                (self._clock(), *row),
            )
        except Exception:
            log.warning("vault usage log write failed", exc_info=True)

    # -- reading it back ----------------------------------------------------------------
    def pairs(self) -> list[dict]:
        """(search, note the model read next) pairs. A read pairs with the latest search before it that is
        no more than PAIR_WINDOW_S old; one search can pair with several reads (it needed more than one)."""
        rows = self._db.execute("SELECT * FROM vault_events ORDER BY id").fetchall()
        out, last = [], None
        for r in rows:
            if r["kind"] == "search":
                last = r
            elif last is not None and r["ts"] - last["ts"] <= PAIR_WINDOW_S and not any(h in r["path"] for h in HOUSEKEEPING):
                results = json.loads(last["results"])
                out.append({
                    "query": last["query"], "also": json.loads(last["also"]), "read": r["path"],
                    "rank": results.index(r["path"]) + 1 if r["path"] in results else None,
                    "confident": bool(last["confident"]),
                })
        return out

    def stats(self) -> dict:
        """Live quality read-out: how often is the note the model went on to read the top result?"""
        pairs = self.pairs()
        n = len(pairs)
        ranked = [p["rank"] for p in pairs]
        answered_from_snippets = self._db.execute(
            "SELECT COUNT(*) c FROM vault_events WHERE kind='search'").fetchone()["c"] - len({p["query"] for p in pairs})
        return {
            "searches_with_no_read_after": max(answered_from_snippets, 0),  # the snippets were enough (or it missed)
            "searches": self._db.execute("SELECT COUNT(*) c FROM vault_events WHERE kind='search'").fetchone()["c"],
            "reads_after_search": n,
            "read_was_top_1": round(sum(r == 1 for r in ranked) / n, 3) if n else None,
            "read_was_top_3": round(sum(r is not None and r <= 3 for r in ranked) / n, 3) if n else None,
            "read_not_in_results": round(sum(r is None for r in ranked) / n, 3) if n else None,
        }

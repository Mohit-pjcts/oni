"""Shared SQLite helper: every store opens through here so WAL is always on and a store can be
used from any thread.

Why a wrapper: stores are created once at startup but used from the event loop, from MCP tool
worker threads and from background jobs. A plain ``sqlite3`` connection refuses cross-thread
use, so this opens with ``check_same_thread=False`` and serialises access with a lock. Each
``execute`` fetches its rows before releasing the lock, so no cursor is shared between threads.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any


class Result:
    """Rows already fetched under the lock, with the cursor API the stores use."""

    def __init__(self, rows: list[sqlite3.Row], lastrowid: int | None) -> None:
        self._rows = rows
        self.lastrowid = lastrowid

    def fetchone(self) -> sqlite3.Row | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[sqlite3.Row]:
        return list(self._rows)


class Db:
    """A thread-safe SQLite connection in WAL mode."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Result:
        with self._lock:
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            return Result(rows, cur.lastrowid)

    def executescript(self, script: str) -> None:
        with self._lock:
            self._conn.executescript(script)


def connect(path: Path) -> Db:
    """Open (creating if needed) a WAL-mode, thread-safe SQLite database."""
    return Db(path)

"""Thread store: Oni owns the transcript, not the engine.

Each Thread keeps its own ordered messages plus the engine-native ``session_id`` used to
resume cheaply (prompt cache stays warm). If the engine changes (Phase B failover), the
messages here are replayed into the new engine, so no context is lost.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from oni.config import get_settings
from oni.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'New thread',
    project_id  TEXT,
    engine      TEXT NOT NULL DEFAULT 'claude',
    session_id  TEXT,
    kind        TEXT NOT NULL DEFAULT 'chat',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id  TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content    TEXT NOT NULL,
    engine     TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id, id);
"""


@dataclass
class Thread:
    id: str
    title: str
    project_id: str | None
    engine: str
    session_id: str | None
    kind: str
    created_at: float
    updated_at: float


@dataclass
class Message:
    id: int
    thread_id: str
    role: str
    content: str
    engine: str | None
    created_at: float


class ThreadStore:
    """SQLite-backed (WAL) registry of Threads and their transcripts."""

    def __init__(self, path: Path | None = None) -> None:
        self._conn = connect(path or get_settings().db_path("threads.sqlite"))
        self._conn.executescript(SCHEMA)
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(threads)").fetchall()}
        if "kind" not in cols:  # databases created before background threads existed
            self._conn.execute("ALTER TABLE threads ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat'")

    def create(self, title: str = "New thread", project_id: str | None = None, kind: str = "chat") -> Thread:
        now = time.time()
        tid = uuid.uuid4().hex[:12]
        self._conn.execute(
            "INSERT INTO threads(id, title, project_id, kind, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (tid, title, project_id, kind, now, now),
        )
        return self.get(tid)  # type: ignore[return-value]

    def get(self, thread_id: str) -> Thread | None:
        row = self._conn.execute("SELECT * FROM threads WHERE id=?", (thread_id,)).fetchone()
        return Thread(**dict(row)) if row else None

    def list(self, limit: int = 100) -> list[Thread]:
        rows = self._conn.execute(
            "SELECT * FROM threads ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [Thread(**dict(r)) for r in rows]

    def rename(self, thread_id: str, title: str) -> None:
        self._conn.execute("UPDATE threads SET title=? WHERE id=?", (title.strip()[:120], thread_id))

    def delete(self, thread_id: str) -> None:
        self._conn.execute("DELETE FROM threads WHERE id=?", (thread_id,))

    def set_session(self, thread_id: str, engine: str, session_id: str | None) -> None:
        """Remember the engine-native session id so the next turn can resume it."""
        self._conn.execute(
            "UPDATE threads SET engine=?, session_id=?, updated_at=? WHERE id=?",
            (engine, session_id, time.time(), thread_id),
        )

    def append(
        self, thread_id: str, role: str, content: str | dict[str, Any], engine: str | None = None
    ) -> int:
        text = content if isinstance(content, str) else json.dumps(content, default=str)
        cur = self._conn.execute(
            "INSERT INTO messages(thread_id, role, content, engine, created_at) VALUES (?,?,?,?,?)",
            (thread_id, role, text, engine, time.time()),
        )
        self._conn.execute("UPDATE threads SET updated_at=? WHERE id=?", (time.time(), thread_id))
        return int(cur.lastrowid)

    def messages(self, thread_id: str, limit: int | None = None) -> list[Message]:
        sql = "SELECT * FROM messages WHERE thread_id=? ORDER BY id"
        rows = self._conn.execute(sql, (thread_id,)).fetchall()
        msgs = [Message(**dict(r)) for r in rows]
        return msgs[-limit:] if limit else msgs

    def replay_prompt(self, thread_id: str, max_chars: int = 60_000) -> str:
        """Render the transcript as text for an engine that has no session to resume.

        Used on failover: the new engine starts fresh, so the prior conversation is
        handed over as one block. Oldest turns are dropped first if it exceeds ``max_chars``.
        """
        lines = [
            f"{m.role.upper()}: {m.content}" for m in self.messages(thread_id) if m.role != "tool"
        ]
        text = "\n\n".join(lines)
        if len(text) > max_chars:
            text = "[earlier conversation omitted]\n\n" + text[-max_chars:]
        return text

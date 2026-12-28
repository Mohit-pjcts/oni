"""Thread store: Oni owns the transcript, not the engine.

Since Spaces (docs/plans/spaces.md) a Thread of ``kind="space"`` is one hidden **session** of a
Space (``project_id`` holds the Space id, ``"none"`` for the no-space bucket). A Space has at most
one open session; it rolls over to a fresh one when its context grows past the budget, so the
user sees one continuous **Stream** while each session stays small. Taint lives on the session
and lasts until rollover or an Untaint click.

Each Thread keeps its own ordered messages plus the engine-native ``session_id`` used to
resume cheaply (prompt cache stays warm). If the engine changes (Phase B failover), the
messages here are replayed into the new engine, so no context is lost.
"""

from __future__ import annotations

import builtins  # inside a class with a list() method, a bare `list[...]` means that method
import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from oni.config import get_settings
from oni.db import connect, load
from oni.notify import Outbox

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

# Columns added after the first release; ALTERed in on open so existing databases keep working.
THREAD_COLUMNS = {
    "kind": "TEXT NOT NULL DEFAULT 'chat'",
    "outside": "INTEGER",  # 1 once the researcher read the web for this session: no taint, but a skill then waits for a click
    "taint": "TEXT",  # JSON list of reasons while the session is tainted, NULL when clean
    "context_tokens": "INTEGER NOT NULL DEFAULT 0",  # prompt size of the session's last model call
    "base_tokens": "INTEGER NOT NULL DEFAULT 0",  # prompt size of its first call (system prompt + tools + preamble)
    "carryover": "TEXT",  # text handed to the session's next turn (a re-filed exchange)
    "closed_at": "REAL",  # set when a session rolls over or is closed
    "logged_at": "REAL",  # when the Working Log last covered this session
}
MESSAGE_COLUMNS = {
    "channel": "TEXT",  # dashboard, talk, cli, phone, job
    "turn_id": "TEXT",
    "reply_to": "INTEGER",  # an assistant message's user message
    # A Stream message's life: queued, running, then done, failed, stopped or interrupted (cut off by a restart).
    # NULL = recorded before states existed, or not a Stream message.
    "state": "TEXT",
    # What it takes to run a queued message again; cleared once it ends, and never returned by an API.
    "run_prompt": "TEXT",
    "run_model": "TEXT",
}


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
    taint: str | None = None
    outside: int | None = None
    context_tokens: int = 0
    base_tokens: int = 0
    carryover: str | None = None
    closed_at: float | None = None
    logged_at: float | None = None

    @property
    def space(self) -> str | None:
        return self.project_id if self.kind == "space" else None

    @property
    def taint_reasons(self) -> list[str]:
        return json.loads(self.taint) if self.taint else []


@dataclass
class Message:
    id: int
    thread_id: str
    role: str
    content: str
    engine: str | None
    created_at: float
    channel: str | None = None
    turn_id: str | None = None
    reply_to: int | None = None
    state: str | None = None


# Everything about a message except how to run it again.
MESSAGE_FIELDS = ("id", "thread_id", "role", "content", "engine", "created_at", "channel", "turn_id", "reply_to", "state")
_MESSAGE_SQL = ", ".join(f"m.{name}" for name in MESSAGE_FIELDS)


@dataclass
class Unfinished:
    """A Stream message the last run of the server left queued or running."""

    message: Message
    space: str
    prompt: str
    model: str | None


class ThreadStore:
    """SQLite-backed (WAL) registry of Threads and their transcripts."""

    def __init__(self, path: Path | None = None) -> None:
        self._conn = connect(path or get_settings().db_path("threads.sqlite"))
        self._conn.executescript(SCHEMA)
        for table, wanted in (("threads", THREAD_COLUMNS), ("messages", MESSAGE_COLUMNS)):
            self._conn.add_columns(table, wanted)
        self.outbox = Outbox(self._conn)
        self.transaction = self._conn.transaction
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_threads_space ON threads(kind, project_id, closed_at)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_state ON messages(state) WHERE state IN ('queued', 'running')")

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
        return load(Thread, row) if row else None

    def list(self, limit: int = 100) -> list[Thread]:
        rows = self._conn.execute(
            "SELECT * FROM threads ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [load(Thread, r) for r in rows]

    def last_messages(self, kinds: tuple[str, ...], quiet_since: float) -> dict[str, int]:
        """Thread id -> its newest message id, for every Thread of these kinds not touched after ``quiet_since``."""
        marks = ",".join("?" * len(kinds))
        rows = self._conn.execute(
            f"SELECT t.id, MAX(m.id) AS last FROM threads t JOIN messages m ON m.thread_id=t.id"
            f" WHERE t.kind IN ({marks}) AND t.updated_at<=? GROUP BY t.id ORDER BY t.updated_at", (*kinds, quiet_since)).fetchall()
        return {r["id"]: int(r["last"]) for r in rows}

    def old_jobs(self, kinds: tuple[str, ...], before: float) -> builtins.list[str]:
        """Threads of these kinds not touched since ``before``, oldest first."""
        marks = ",".join("?" * len(kinds))
        rows = self._conn.execute(f"SELECT id FROM threads WHERE kind IN ({marks}) AND updated_at<? ORDER BY updated_at",
                                  (*kinds, before)).fetchall()
        return [r["id"] for r in rows]

    def delete_jobs(self, thread_ids: builtins.list[str], kinds: tuple[str, ...], before: float) -> int:
        """Delete these Threads and their messages. The kind and age are checked again here, so a wrong id cannot take a
        conversation with it."""
        ids, marks = ",".join("?" * len(thread_ids)), ",".join("?" * len(kinds))
        return self._conn.execute(f"DELETE FROM threads WHERE id IN ({ids}) AND kind IN ({marks}) AND updated_at<?",
                                  (*thread_ids, *kinds, before)).rowcount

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
        self, thread_id: str, role: str, content: str | dict[str, Any], engine: str | None = None,
        channel: str | None = None, turn_id: str | None = None, reply_to: int | None = None,
        state: str | None = None, run_prompt: str | None = None, run_model: str | None = None,
    ) -> int:
        text = content if isinstance(content, str) else json.dumps(content, default=str)
        cur = self._conn.execute(
            "INSERT INTO messages(thread_id, role, content, engine, created_at, channel, turn_id, reply_to, state,"
            " run_prompt, run_model) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (thread_id, role, text, engine, time.time(), channel, turn_id, reply_to, state, run_prompt, run_model),
        )
        self._conn.execute("UPDATE threads SET updated_at=? WHERE id=?", (time.time(), thread_id))
        assert cur.lastrowid is not None  # an INSERT always sets it
        return cur.lastrowid

    def messages(self, thread_id: str, limit: int | None = None) -> builtins.list[Message]:
        sql = f"SELECT {_MESSAGE_SQL} FROM messages m WHERE thread_id=? ORDER BY id"
        rows = self._conn.execute(sql, (thread_id,)).fetchall()
        msgs = [load(Message, r) for r in rows]
        return msgs[-limit:] if limit else msgs

    def replay_prompt(self, thread_id: str, max_chars: int = 60_000, upto: int | None = None) -> str:
        """Render the transcript as text for an engine that has no session to resume.

        Used on failover: the new engine starts fresh, so the prior conversation is
        handed over as one block. Oldest turns are dropped first if it exceeds ``max_chars``.
        """
        lines = [
            f"{m.role.upper()}: {m.content}" for m in self.messages(thread_id)
            if m.role != "tool" and (upto is None or m.id <= upto)  # never replay messages still queued behind
        ]
        text = "\n\n".join(lines)
        if len(text) > max_chars:
            text = "[earlier conversation omitted]\n\n" + text[-max_chars:]
        return text

    # ---- Space sessions ----------------------------------------------------------------------

    def open_session(self, space: str) -> Thread | None:
        row = self._conn.execute(
            "SELECT * FROM threads WHERE kind='space' AND project_id=? AND closed_at IS NULL"
            " ORDER BY created_at DESC LIMIT 1", (space,),
        ).fetchone()
        return load(Thread, row) if row else None

    def session_for(self, space: str) -> Thread:
        """The Space's open session, creating a fresh one if there is none."""
        return self.open_session(space) or self.create(space, project_id=space, kind="space")

    def sessions(self, space: str | None = None, open_only: bool = False) -> builtins.list[Thread]:
        sql, args = "SELECT * FROM threads WHERE kind='space'", []
        if space is not None:
            sql, args = sql + " AND project_id=?", [space]
        if open_only:
            sql += " AND closed_at IS NULL"
        return [load(Thread, r) for r in self._conn.execute(sql + " ORDER BY created_at", args).fetchall()]

    def close_session(self, thread_id: str) -> None:
        self._conn.execute("UPDATE threads SET closed_at=? WHERE id=? AND closed_at IS NULL", (time.time(), thread_id))

    def set_context_tokens(self, thread_id: str, tokens: int) -> None:
        """Record the latest prompt size; the first one becomes the session's fixed baseline."""
        self._conn.execute(
            "UPDATE threads SET context_tokens=?, base_tokens=CASE WHEN base_tokens=0 THEN ? ELSE base_tokens END"
            " WHERE id=?", (int(tokens), int(tokens), thread_id))

    def set_logged(self, thread_id: str) -> None:
        self._conn.execute("UPDATE threads SET logged_at=? WHERE id=?", (time.time(), thread_id))

    def add_taint(self, thread_id: str, reason: str) -> builtins.list[str]:
        t = self.get(thread_id)
        reasons = t.taint_reasons if t else []
        if reason not in reasons:
            reasons.append(reason)
            self._conn.execute("UPDATE threads SET taint=? WHERE id=?", (json.dumps(reasons), thread_id))
        return reasons

    def clear_taint(self, thread_id: str) -> None:
        self._conn.execute("UPDATE threads SET taint=NULL, outside=NULL WHERE id=?", (thread_id,))

    def mark_outside(self, thread_id: str) -> None:
        self._conn.execute("UPDATE threads SET outside=1 WHERE id=?", (thread_id,))

    def set_carryover(self, thread_id: str, text: str | None) -> None:
        self._conn.execute("UPDATE threads SET carryover=? WHERE id=?", (text, thread_id))

    def add_carryover(self, thread_id: str, text: str) -> None:
        t = self.get(thread_id)
        joined = "\n\n".join(x for x in ((t.carryover if t else None), text) if x)
        self.set_carryover(thread_id, joined)

    # ---- the Stream: every Space session's messages as one timeline ------------------------

    def stream(self, before: int | None = None, limit: int = 50, space: str | None = None,
               query: str | None = None, since: float | None = None, after: int | None = None) -> builtins.list[dict[str, Any]]:
        """A page of the Stream, oldest first. ``before`` pages back from a message; ``since`` (jump to a date) reads
        forward from a time instead; ``space`` filters to one Space; ``query`` is a plain substring search."""
        sql = (f"SELECT {_MESSAGE_SQL}, t.project_id AS space FROM messages m JOIN threads t ON t.id = m.thread_id"
               " WHERE t.kind='space' AND m.role IN ('user','assistant')")
        args: list[Any] = []
        if before is not None:
            sql += " AND m.id < ?"
            args.append(before)
        if space is not None:
            sql += " AND t.project_id = ?"
            args.append(space)
        if after is not None:
            sql += " AND m.id > ?"
            args.append(after)
        if since is not None:
            sql += " AND m.created_at >= ?"
            args.append(since)
        if query:
            sql += " AND m.content LIKE ? ESCAPE '\\'"
            args.append("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        forward = (since is not None or after is not None) and before is None
        sql += " ORDER BY m.id " + ("ASC" if forward else "DESC") + " LIMIT ?"
        args.append(limit)
        rows = [dict(r) for r in self._conn.execute(sql, args).fetchall()]
        return rows if forward else list(reversed(rows))

    def message(self, message_id: int) -> Message | None:
        row = self._conn.execute(f"SELECT {_MESSAGE_SQL} FROM messages m WHERE id=?", (message_id,)).fetchone()
        return load(Message, row) if row else None

    def reply_of(self, message_id: int) -> Message | None:
        row = self._conn.execute(
            f"SELECT {_MESSAGE_SQL} FROM messages m WHERE reply_to=? AND role='assistant' ORDER BY id LIMIT 1", (message_id,)
        ).fetchone()
        return load(Message, row) if row else None

    def delete_message(self, message_id: int) -> None:
        self._conn.execute("DELETE FROM messages WHERE id=?", (message_id,))

    # ---- a Stream message's state ------------------------------------------------------------

    def start_message(self, message_id: int, turn_id: str) -> None:
        """Its turn begins now. From here on it is never run again on its own: it may already have acted."""
        self._conn.execute("UPDATE messages SET state='running', turn_id=? WHERE id=?", (turn_id, message_id))

    def finish_message(self, message_id: int, state: str) -> None:
        self._conn.execute("UPDATE messages SET state=?, run_prompt=NULL, run_model=NULL WHERE id=?", (state, message_id))

    def interrupt_message(self, msg: Message, reply: str) -> None:
        """Mark a message cut off and say so in the Stream, in one step (a running message with a reply counts as done)."""
        with self._conn.transaction():
            self.finish_message(msg.id, "interrupted")
            self.append(msg.thread_id, "assistant", reply, channel=msg.channel, turn_id=msg.turn_id, reply_to=msg.id)

    def unfinished(self) -> builtins.list[Unfinished]:
        """What was queued or running when the server last went away, oldest first."""
        rows = self._conn.execute(
            f"SELECT {_MESSAGE_SQL}, m.run_prompt, m.run_model, t.project_id AS space FROM messages m"
            " JOIN threads t ON t.id=m.thread_id WHERE m.state IN ('queued', 'running') ORDER BY m.id").fetchall()
        return [Unfinished(Message(**{name: r[name] for name in MESSAGE_FIELDS}), r["space"] or "none",
                           r["run_prompt"] or r["content"], r["run_model"]) for r in rows]

    def move_messages(self, ids: builtins.list[int], thread_id: str) -> None:
        for i in ids:
            self._conn.execute("UPDATE messages SET thread_id=? WHERE id=?", (thread_id, i))

    def last_user_message(self) -> dict[str, Any] | None:
        row = self._conn.execute(
            f"SELECT {_MESSAGE_SQL}, t.project_id AS space FROM messages m JOIN threads t ON t.id=m.thread_id"
            " WHERE t.kind='space' AND m.role='user' ORDER BY m.id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def recent_exchanges(self, space: str, turns: int = 4) -> builtins.list[Message]:
        """The Space's last ``turns`` user messages and their replies, across sessions."""
        rows = self._conn.execute(
            f"SELECT {_MESSAGE_SQL} FROM messages m JOIN threads t ON t.id=m.thread_id"
            " WHERE t.kind='space' AND t.project_id=? AND m.role IN ('user','assistant')"
            " ORDER BY m.id DESC LIMIT ?", (space, turns * 2),
        ).fetchall()
        return [load(Message, r) for r in reversed(rows)]

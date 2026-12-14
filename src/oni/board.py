"""Kanban board store (ported from v1 `board_store.py`, Phase 20).

Local, in-app, trivially reversible state, so the model gets full CRUD with no approval gate (Mohit's
explicit v1 call; revisit only if a task ever triggers something external). Tasks are addressed by their
human ref ("ONI-3"), which is what the model sees and Mohit says aloud; the raw id also works.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from oni.config import get_settings
from oni.db import connect

COLUMNS = ("todo", "in-progress", "in-review", "done")
PRIORITIES = ("high", "medium", "low")

SCHEMA = """
CREATE TABLE IF NOT EXISTS board_items (
    id TEXT PRIMARY KEY, col TEXT NOT NULL, ref TEXT NOT NULL UNIQUE, priority TEXT NOT NULL,
    title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ref_counter (id INTEGER PRIMARY KEY CHECK (id = 1), next_value INTEGER NOT NULL);
"""


class BoardError(ValueError):
    """Bad input or unknown task; the message is shown to the model."""


@dataclass(frozen=True)
class Task:
    id: str
    column: str
    ref: str
    priority: str
    title: str
    description: str
    position: int
    created_at: str
    updated_at: str
    space: str | None = None  # the Space it was made in (a tag; the board itself stays global)

    def to_dict(self) -> dict:
        return asdict(self)

    def line(self) -> str:
        tag = f" #{self.space}" if self.space else ""
        return f"{self.ref} [{self.column}] ({self.priority}) {self.title!r}{tag}" + (f" — {self.description}" if self.description else "")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _task(row) -> Task:
    return Task(row["id"], row["col"], row["ref"], row["priority"], row["title"], row["description"],
                row["position"], row["created_at"], row["updated_at"], row["space"])


class Board:
    def __init__(self, path: Path | None = None) -> None:
        self._db = connect(path or get_settings().db_path("board.sqlite"))
        self._db.executescript(SCHEMA)
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(board_items)").fetchall()}
        if "space" not in cols:  # added with Spaces (STEPS 44)
            self._db.execute("ALTER TABLE board_items ADD COLUMN space TEXT")

    def list(self) -> list[Task]:
        return [_task(r) for r in self._db.execute("SELECT * FROM board_items ORDER BY col, position").fetchall()]

    def _find(self, ref_or_id: str) -> Task:
        row = self._db.execute("SELECT * FROM board_items WHERE ref=? OR id=?", (ref_or_id.strip(), ref_or_id.strip())).fetchone()
        if row is None:
            raise BoardError(f"no task '{ref_or_id}' on the board")
        return _task(row)

    @staticmethod
    def _check(column: str | None = None, priority: str | None = None) -> None:
        if column is not None and column not in COLUMNS:
            raise BoardError(f"column must be one of {', '.join(COLUMNS)}")
        if priority is not None and priority not in PRIORITIES:
            raise BoardError(f"priority must be one of {', '.join(PRIORITIES)}")

    def _next_position(self, column: str) -> int:
        row = self._db.execute("SELECT COALESCE(MAX(position), -1) + 1 AS p FROM board_items WHERE col=?", (column,)).fetchone()
        return int(row["p"])

    def create(self, title: str, column: str = "todo", priority: str = "medium", description: str = "",
               space: str | None = None) -> Task:
        if not title.strip():
            raise BoardError("a task needs a title")
        self._check(column, priority)
        row = self._db.execute("SELECT next_value FROM ref_counter WHERE id=1").fetchone()
        n = int(row["next_value"]) if row else 1
        self._db.execute("INSERT INTO ref_counter(id, next_value) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET next_value=excluded.next_value", (n + 1,))
        now, tid = _now(), uuid.uuid4().hex
        self._db.execute(
            "INSERT INTO board_items(id, col, ref, priority, title, description, position, created_at, updated_at, space) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tid, column, f"ONI-{n}", priority, title.strip(), description, self._next_position(column), now, now, space or None),
        )
        return self._find(tid)

    def update(self, ref_or_id: str, title: str | None = None, description: str | None = None, priority: str | None = None) -> Task:
        t = self._find(ref_or_id)
        self._check(priority=priority)
        if title is not None and not title.strip():
            raise BoardError("a task needs a title")
        self._db.execute(
            "UPDATE board_items SET title=?, description=?, priority=?, updated_at=? WHERE id=?",
            (title.strip() if title is not None else t.title, description if description is not None else t.description,
             priority or t.priority, _now(), t.id),
        )
        return self._find(t.id)

    def move(self, ref_or_id: str, column: str, position: int | None = None) -> Task:
        """Put a task in ``column``, at ``position`` among that column's cards (end of the column when omitted)."""
        t = self._find(ref_or_id)
        self._check(column=column)
        if position is None:
            if t.column != column:
                self._db.execute("UPDATE board_items SET col=?, position=?, updated_at=? WHERE id=?",
                                 (column, self._next_position(column), _now(), t.id))
            return self._find(t.id)
        others = [r["id"] for r in self._db.execute(
            "SELECT id FROM board_items WHERE col=? AND id<>? ORDER BY position", (column, t.id)).fetchall()]
        others.insert(max(0, min(position, len(others))), t.id)
        self._db.execute("UPDATE board_items SET col=?, updated_at=? WHERE id=?", (column, _now(), t.id))
        for i, tid in enumerate(others):  # renumber the column so positions stay dense and ordered
            self._db.execute("UPDATE board_items SET position=? WHERE id=?", (i, tid))
        return self._find(t.id)

    def delete(self, ref_or_id: str) -> Task:
        t = self._find(ref_or_id)
        self._db.execute("DELETE FROM board_items WHERE id=?", (t.id,))
        return t

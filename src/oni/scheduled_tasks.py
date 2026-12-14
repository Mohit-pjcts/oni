"""Do-this-at-a-time tasks: "call Rishabh at 1:00", "every weekday at 8 check my inbox".

Why this exists: Oni's main agent has Claude Code's built-in ``CronCreate``, which only lives inside one
engine session and is lost when it ends (a 1:00am call was "scheduled" that way and never ran). Tasks live
here instead, in SQLite, so they survive restarts. The oni-tools process writes rows (the ``schedule_task``
tools) and the server process runs them (:class:`TaskRunner`, ticking every 30 s); both open the same file.

A due task is submitted to the Stream like a message from Mohit, pinned to the Space it was created in, so it
runs the real agent with the real tools and the real approval gates: a scheduled send still waits for a click.
A task more than :data:`GRACE_SECONDS` late (the Mac was asleep or the server down) is marked ``missed`` and
Mohit is told, rather than firing a stale action at a surprising moment.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from oni.config import get_settings
from oni.db import connect
from oni.notify import Notifier
from oni.scheduler import HKT

log = logging.getLogger(__name__)

GRACE_SECONDS = 600
REPEATS = ("", "daily", "weekdays", "weekly")
SCHEMA = """
CREATE TABLE IF NOT EXISTS scheduled_tasks (
    id         TEXT PRIMARY KEY,
    prompt     TEXT NOT NULL,
    run_at     REAL NOT NULL,
    repeat     TEXT NOT NULL DEFAULT '',
    space      TEXT,
    status     TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    last_run   REAL,
    note       TEXT NOT NULL DEFAULT ''
);
"""


class TaskError(ValueError):
    pass


@dataclass
class ScheduledTask:
    id: str
    prompt: str
    run_at: float
    repeat: str
    space: str | None
    status: str  # pending | running | done | missed | cancelled
    created_at: float
    last_run: float | None
    note: str

    def when(self) -> str:
        return datetime.fromtimestamp(self.run_at, HKT).strftime("%a %d %b %H:%M")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"when": self.when()}


def parse_when(at: str = "", in_minutes: float | None = None, now: datetime | None = None) -> datetime:
    """The run time in HKT from ``at`` (``YYYY-MM-DDTHH:MM`` or ``HH:MM`` = next occurrence) or ``in_minutes``."""
    now = (now or datetime.now(HKT)).astimezone(HKT)
    if in_minutes is not None:
        if in_minutes <= 0:
            raise TaskError("in_minutes must be positive")
        return now + timedelta(minutes=in_minutes)
    text = at.strip().replace(" ", "T")
    if not text:
        raise TaskError("give `at` (YYYY-MM-DDTHH:MM, Hong Kong time, or HH:MM) or `in_minutes`")
    try:
        if len(text) <= 5:  # HH:MM -> today if still ahead, else tomorrow
            hh, mm = (int(x) for x in text.split(":"))
            when = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            return when if when > now else when + timedelta(days=1)
        when = datetime.fromisoformat(text)
    except ValueError as e:
        raise TaskError(f"cannot read time {at!r}: use YYYY-MM-DDTHH:MM or HH:MM (Hong Kong time)") from e
    return when.replace(tzinfo=HKT) if when.tzinfo is None else when.astimezone(HKT)


def next_after(run_at: float, repeat: str, now: float) -> float | None:
    """The next run of a repeating task strictly after ``now`` (HKT wall-clock time kept), or None if it doesn't repeat."""
    if not repeat:
        return None
    nxt = datetime.fromtimestamp(run_at, HKT)
    while nxt.timestamp() <= now or (repeat == "weekdays" and nxt.weekday() >= 5):
        nxt += timedelta(days=7 if repeat == "weekly" else 1)
    return nxt.timestamp()


class TaskStore:
    def __init__(self, path=None) -> None:
        self._db = connect(path or get_settings().db_path("scheduled_tasks.sqlite"))
        self._db.executescript(SCHEMA)

    def add(self, prompt: str, when: datetime, repeat: str = "", space: str | None = None, now: float | None = None) -> ScheduledTask:
        now = time.time() if now is None else now
        if not prompt.strip():
            raise TaskError("prompt is required: say exactly what Oni should do at that time")
        if repeat not in REPEATS:
            raise TaskError(f"repeat must be one of {', '.join(repr(r) for r in REPEATS)}")
        if when.timestamp() <= now:
            raise TaskError(f"{when.strftime('%H:%M on %d %b')} is already past; pick a future time")
        tid = uuid.uuid4().hex[:8]
        self._db.execute("INSERT INTO scheduled_tasks(id, prompt, run_at, repeat, space, created_at) VALUES (?,?,?,?,?,?)",
                         (tid, prompt.strip(), when.timestamp(), repeat, space, now))
        return self.get(tid)  # type: ignore[return-value]

    def get(self, tid: str) -> ScheduledTask | None:
        r = self._db.execute("SELECT * FROM scheduled_tasks WHERE id=?", (tid,)).fetchone()
        return ScheduledTask(**dict(r)) if r else None

    def pending(self) -> list[ScheduledTask]:
        rows = self._db.execute("SELECT * FROM scheduled_tasks WHERE status='pending' ORDER BY run_at").fetchall()
        return [ScheduledTask(**dict(r)) for r in rows]

    def recent(self, limit: int = 10) -> list[ScheduledTask]:
        rows = self._db.execute("SELECT * FROM scheduled_tasks WHERE status!='pending' ORDER BY COALESCE(last_run, created_at) DESC LIMIT ?",
                                (limit,)).fetchall()
        return [ScheduledTask(**dict(r)) for r in rows]

    def cancel(self, tid: str) -> ScheduledTask | None:
        task = self.get(tid)
        if task is None or task.status != "pending":
            return None
        self._db.execute("UPDATE scheduled_tasks SET status='cancelled' WHERE id=?", (tid,))
        return self.get(tid)

    def claim(self, tid: str, status: str, note: str = "", now: float | None = None) -> bool:
        """Move a pending task out of ``pending`` exactly once (a repeating task is re-armed by :meth:`rearm`)."""
        self._db.execute("UPDATE scheduled_tasks SET status=?, last_run=?, note=? WHERE id=? AND status='pending'",
                         (status, time.time() if now is None else now, note, tid))
        got = self.get(tid)
        return got is not None and got.status == status and got.note == note

    def finish(self, tid: str, status: str, note: str = "") -> None:
        self._db.execute("UPDATE scheduled_tasks SET status=?, note=? WHERE id=?", (status, note, tid))

    def rearm(self, task: ScheduledTask, now: float) -> None:
        nxt = next_after(task.run_at, task.repeat, now)
        if nxt is not None:
            self._db.execute("UPDATE scheduled_tasks SET status='pending', run_at=? WHERE id=?", (nxt, task.id))


def framed(task: ScheduledTask) -> str:
    """What the agent is told when the task fires: it must act now, with no one waiting to be asked."""
    return (f"[Scheduled task {task.id}, set earlier by Mohit for {task.when()} HKT. It is time: do it now with your tools, "
            f"without asking him to repeat anything, then say in a line or two what you did.]\n\n{task.prompt}")


class TaskRunner:
    def __init__(self, store: TaskStore, stream: Any, notifier: Notifier | None = None) -> None:
        self.store, self.stream = store, stream
        self.notifier = notifier or Notifier()

    async def run_due(self, now: datetime | None = None) -> list[str]:
        """Fire every pending task whose time has come; mark ones too late as missed. Returns the ids fired."""
        t = (now or datetime.now(HKT)).timestamp()
        fired = []
        for task in self.store.pending():
            if task.run_at > t:
                continue
            late = t - task.run_at
            if late > GRACE_SECONDS:
                if self.store.claim(task.id, "missed", f"{int(late // 60)} min late: Oni was not running", now=t):
                    self.store.rearm(task, t)
                    self.notifier.notify(f"Missed scheduled task ({task.when()}): {task.prompt[:140]}")
                continue
            if not self.store.claim(task.id, "running", now=t):
                continue
            try:
                await self.stream.submit(f"⏰ {task.prompt}", channel="scheduled", pinned=task.space, prompt=framed(task))
            except Exception as e:  # a vanished Space, an empty prompt: record it, never crash the ticker
                log.exception("scheduled task %s failed to start", task.id)
                self.store.finish(task.id, "missed", f"could not start: {e}")
                self.notifier.notify(f"Scheduled task could not start ({task.when()}): {task.prompt[:140]}")
            else:
                self.store.finish(task.id, "done", "submitted to the Stream")
                fired.append(task.id)
            self.store.rearm(task, t)
        return fired

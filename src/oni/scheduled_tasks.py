"""Do-this-at-a-time tasks: "call Rishabh at 1:00", "every weekday at 8 check my inbox".

Why this exists: Oni's main agent has Claude Code's built-in ``CronCreate``, which only lives inside one
engine session and is lost when it ends (a 1:00am call was "scheduled" that way and never ran). Tasks live
here instead, in SQLite, so they survive restarts. The oni-tools process writes rows (the ``schedule_task``
tools) and the server process runs them (:class:`TaskRunner`, ticking every 30 s); both open the same file.

A due task is submitted to the Stream like a message from Mohit, pinned to the Space it was created in, so it
runs the real agent with the real tools and the real approval gates: a scheduled send still waits for a click.

Lifecycle: pending -> running -> done | failed | missed | cancelled. A task is ``running`` until its own turn ends (also
while it waits for an approval) and ``done`` only if that turn succeeded. A repeating task goes back to ``pending`` for
its next time and keeps the outcome in ``last_status``. Mohit is told about every failure and miss; the message is saved
with the row, so a crash or a failed send only delays it.

A task more than :data:`GRACE_SECONDS` late (the Mac was asleep, the server down, or Claude unavailable) is ``missed``
rather than firing a stale action at a surprising moment. One that was ``running`` when the server went away is
``failed`` and never re-run: it may already have acted.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from typing import Any

from oni.config import get_settings
from oni.db import connect
from oni.notify import Notifier, tell
from oni.outage import WHAT, OutageMonitor
from oni.scheduler import HKT
from oni.stream import Outcome, tool_names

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
# Added after the first release; ALTERed in on open so existing databases keep working.
COLUMNS = {
    "last_status": "TEXT",  # how the latest run ended; a repeating task's own status is already pending again
    "held": "TEXT",  # why a due task has not been started yet (Claude is down)
    "tell": "TEXT",  # an iMessage about this task that Mohit has not received yet
}
CUT_OFF = "Oni restarted before it finished; it was not run again because it may already have acted"


class TaskError(ValueError):
    pass


@dataclass
class ScheduledTask:
    id: str
    prompt: str
    run_at: float
    repeat: str
    space: str | None
    status: str  # pending | running | done | failed | missed | cancelled
    created_at: float
    last_run: float | None
    note: str  # why the latest run ended as it did
    last_status: str | None = None
    held: str | None = None
    tell: str | None = None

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


_FIELDS = {f.name for f in fields(ScheduledTask)}


def _task(row: Any) -> ScheduledTask:
    return ScheduledTask(**{k: v for k, v in dict(row).items() if k in _FIELDS})  # a newer process may have added columns


class TaskStore:
    def __init__(self, path=None) -> None:
        self._db = connect(path or get_settings().db_path("scheduled_tasks.sqlite"))
        self._db.executescript(SCHEMA)
        self._db.add_columns("scheduled_tasks", COLUMNS)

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
        return _task(r) if r else None

    def _with_status(self, status: str) -> list[ScheduledTask]:
        return [_task(r) for r in self._db.execute("SELECT * FROM scheduled_tasks WHERE status=? ORDER BY run_at", (status,)).fetchall()]

    def pending(self) -> list[ScheduledTask]:
        return self._with_status("pending")

    def running(self) -> list[ScheduledTask]:
        return self._with_status("running")

    def recent(self, limit: int = 10) -> list[ScheduledTask]:
        """The latest tasks that are over for good."""
        rows = self._db.execute("SELECT * FROM scheduled_tasks WHERE status NOT IN ('pending', 'running')"
                                " ORDER BY COALESCE(last_run, created_at) DESC LIMIT ?", (limit,)).fetchall()
        return [_task(r) for r in rows]

    def cancel(self, tid: str) -> ScheduledTask | None:
        """Cancel a pending task. A repeating task that is running right now finishes this run and does not come back
        (its own turn may be the one asking)."""
        if self._db.execute("UPDATE scheduled_tasks SET status='cancelled' WHERE id=? AND status='pending'", (tid,)).rowcount:
            return self.get(tid)
        if self._db.execute("UPDATE scheduled_tasks SET repeat='' WHERE id=? AND status='running' AND repeat!=''", (tid,)).rowcount:
            return self.get(tid)
        return None

    def claim(self, tid: str, now: float | None = None) -> bool:
        """Move a pending task to ``running``. True for exactly one caller, whatever else has the file open."""
        return self._db.execute(
            "UPDATE scheduled_tasks SET status='running', last_run=?, note='', held=NULL WHERE id=? AND status='pending'",
            (time.time() if now is None else now, tid)).rowcount == 1

    def hold(self, tid: str, why: str) -> None:
        self._db.execute("UPDATE scheduled_tasks SET held=? WHERE id=? AND status='pending' AND held IS NOT ?", (why, tid, why))

    def settle(self, task: ScheduledTask, status: str, note: str = "", now: float | None = None, tell: str | None = None) -> bool:
        """Record how a run ended and arm a repeating task's next one, in one step so a crash cannot separate them.
        ``task.status`` is the state being left. False if the row has moved on since."""
        now = time.time() if now is None else now
        while (cur := self.get(task.id)) is not None and cur.status == task.status:
            nxt = next_after(cur.run_at, cur.repeat, now)
            if self._db.execute(  # the repeat check: oni-tools may cancel the repetition between the read and the write
                "UPDATE scheduled_tasks SET status=?, last_status=?, note=?, run_at=?, last_run=?, held=NULL,"
                " tell=COALESCE(?, tell) WHERE id=? AND status=? AND repeat=?",
                ("pending" if nxt else status, status, note, nxt or cur.run_at,
                 cur.last_run if cur.status == "running" else now, tell, task.id, task.status, cur.repeat),
            ).rowcount:
                return True
        return False

    def to_tell(self) -> list[tuple[str, str]]:
        rows = self._db.execute("SELECT id, tell FROM scheduled_tasks WHERE tell IS NOT NULL ORDER BY last_run").fetchall()
        return [(r["id"], r["tell"]) for r in rows]

    def told(self, tid: str, text: str) -> None:
        self._db.execute("UPDATE scheduled_tasks SET tell=NULL WHERE id=? AND tell=?", (tid, text))


def framed(task: ScheduledTask) -> str:
    """What the agent is told when the task fires: it must act now, with no one waiting to be asked."""
    return (f"[Scheduled task {task.id}, set earlier by Mohit for {task.when()} HKT. It is time: do it now with your tools, "
            f"without asking him to repeat anything, then say in a line or two what you did.]\n\n{task.prompt}")


class TaskRunner:
    def __init__(self, store: TaskStore, stream: Any, notifier: Notifier | None = None, outage: OutageMonitor | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.store, self.stream, self.outage, self.clock = store, stream, outage, clock
        self.notifier = notifier or Notifier()
        self._following: set[asyncio.Task] = set()
        self._telling = asyncio.Lock()

    def recover(self, now: datetime | None = None) -> list[str]:
        """At startup, before the ticker: a task still ``running`` was cut off when the server went away. The first tick
        tells Mohit (a send can take 30 s, and startup should not wait for it)."""
        t = now.timestamp() if now else self.clock()
        return [task.id for task in self.store.running() if self._settle(task, "failed", CUT_OFF, t)]

    async def close(self) -> None:
        """Stop following. Rows stay ``running``, like after a crash, and :meth:`recover` reports them."""
        for follower in self._following:
            follower.cancel()
        await asyncio.gather(*self._following, return_exceptions=True)

    async def run_due(self, now: datetime | None = None) -> list[str]:
        """Start every pending task whose time has come, hold it while Claude is down, mark ones too late as missed, and
        deliver what Mohit has not been told. Returns the ids started; each run is followed to its end separately."""
        t = now.timestamp() if now else self.clock()
        fired = []
        for task in self.store.pending():
            if task.run_at > t:
                continue
            down = self.outage.state() if self.outage else None
            late = t - task.run_at
            if late > GRACE_SECONDS:
                why = task.held or "Oni was not running"
                if down and down["since"] <= task.run_at + GRACE_SECONDS:
                    why = WHAT[down["kind"]]
                self._settle(task, "missed", f"{int(late // 60)} min late: {why}", t)
            elif down:
                self.store.hold(task.id, WHAT[down["kind"]])
            elif self.store.claim(task.id, t):
                task.status = "running"
                if await self._start(task, t):
                    fired.append(task.id)
        await self._deliver()
        return fired

    async def _start(self, task: ScheduledTask, t: float) -> bool:
        finished: asyncio.Future[Outcome] = asyncio.get_running_loop().create_future()
        began = self.clock()
        try:
            await self.stream.submit(f"⏰ {task.prompt}", channel="scheduled", pinned=task.space, prompt=framed(task), finished=finished)
        except Exception as e:  # a vanished Space, an empty prompt: record it, never crash the ticker
            log.exception("scheduled task %s failed to start", task.id)
            self._settle(task, "failed", f"could not start: {e}", t)
            return False
        follower = asyncio.create_task(self._follow(task, finished, t, began))
        self._following.add(follower)
        follower.add_done_callback(self._following.discard)
        return True

    async def _follow(self, task: ScheduledTask, finished: asyncio.Future[Outcome], t: float, began: float) -> None:
        """Wait for this very message to end, then record what happened."""
        outcome = await finished
        now = t + self.clock() - began
        try:
            if outcome.status == "done":
                self._settle(task, "done", "", now)
            elif outcome.status == "failed":
                did = f" (it had already called: {tool_names(outcome.tools)})" if outcome.tools else ""
                self._settle(task, "failed", outcome.reason + did, now)
            else:
                self._settle(task, "cancelled", "Mohit stopped it" if outcome.status == "stopped" else "Mohit took it out of the queue", now)
            await self._deliver()
        except Exception:  # the row stays running, so the next start reports it
            log.exception("could not record the end of scheduled task %s", task.id)

    def _settle(self, task: ScheduledTask, status: str, note: str, now: float) -> bool:
        words = {"failed": "Scheduled task failed", "missed": "Missed scheduled task"}.get(status)
        text = f"{words} ({task.when()}): {task.prompt[:140]}\nWhy: {note[:300]}" if words else None
        return self.store.settle(task, status, note, now, text)

    async def _deliver(self) -> None:
        async with self._telling:  # the ticker and a run that just ended may both get here
            for tid, text in self.store.to_tell():
                sent = await tell(self.notifier, text, on_sent=lambda tid=tid, text=text: self.store.told(tid, text))
                if sent is None:
                    self.store.told(tid, text)  # nowhere to send it; the row still says what happened
                elif not sent:
                    return  # the next tick tries again

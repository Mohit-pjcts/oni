"""Unattended automations (v1 Phase 24), with standing permissions for email.

An automation is a goal prompt run daily (or on demand) with NO human present, optionally pre-approved to
perform specific send actions. Constraints, all enforced in code rather than by prompt:

* Only ``send_email`` uses pre-approval. Legacy text permissions remain readable (:data:`oni.policy.PRE_APPROVABLE`), and only
  to the exact recipients listed on the automation (see :class:`oni.policy.PreApproval`).
* It applies only while the turn is CLEAN. If the automation reads an email or web page first, the turn is
  tainted and the send asks like any other; with nobody there, that approval times out and is denied.
* Automations are created, changed and run only through loopback-only REST endpoints (a standing permission
  must come from a human at the Mac), never through a model tool.
* Every run records which tools it called with what arguments (the after-the-fact review there is no
  before-the-fact review for), and notifies Mohit's own phone with the outcome.
* Runs on Haiku on the subscription, yielding to interactive use; no per-token spend.
* A run is on disk before its turn begins. One that a restart cut off is ``interrupted``: Mohit is told, and it does not
  run again that day, because a pre-approved send may already have gone out and nobody would be asked about the second.
"""

from __future__ import annotations

import builtins  # inside a class with a list() method, a bare `list[...]` means that method
import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from oni.config import get_settings
from oni.db import connect
from oni.events import already_called
from oni.jobs import JobResult, run_job
from oni.notify import Notifier, Outbox
from oni.outage import redact
from oni.policy import ONI_PREFIX, PRE_APPROVABLE, PreApproval
from oni.scheduler import HKT
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

CUT_OFF = "Oni restarted before it finished; it will not run again today because it may already have acted"
SCHEMA = """
CREATE TABLE IF NOT EXISTS automations (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    goal         TEXT NOT NULL,
    hour         INTEGER,
    pre_approved TEXT NOT NULL DEFAULT '[]',
    enabled      INTEGER NOT NULL DEFAULT 1,
    created_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    automation_id TEXT NOT NULL REFERENCES automations(id) ON DELETE CASCADE,
    started_at    REAL NOT NULL,
    day           TEXT NOT NULL,
    status        TEXT NOT NULL,
    thread_id     TEXT,
    summary       TEXT NOT NULL DEFAULT '',
    tool_calls    TEXT NOT NULL DEFAULT '[]'
);
"""


class AutomationError(ValueError):
    pass


@dataclass
class Automation:
    id: str
    name: str
    goal: str
    hour: int | None
    pre_approved: list[dict[str, Any]]
    enabled: bool
    created_at: float
    last_run: dict[str, Any] | None = field(default=None)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()

    def approvals(self) -> tuple[PreApproval, ...]:
        return tuple(PreApproval(p["tool"], tuple(p["recipients"])) for p in self.pre_approved)


def _validate(pre_approved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for p in pre_approved:
        tool, recipients = p.get("tool"), [str(r).strip() for r in p.get("recipients", []) if str(r).strip()]
        if tool not in PRE_APPROVABLE:
            raise AutomationError(f"{tool!r} cannot be pre-approved; only {', '.join(PRE_APPROVABLE)}")
        if not recipients:
            raise AutomationError(f"pre-approving {tool} needs at least one exact recipient")
        out.append({"tool": tool, "recipients": recipients})
    return out


class AutomationStore:
    def __init__(self, path=None) -> None:
        self._db = connect(path or get_settings().db_path("automations.sqlite"))
        self._db.executescript(SCHEMA)
        self.outbox = Outbox(self._db)

    def create(self, name: str, goal: str, hour: int | None = None, pre_approved: builtins.list[dict] | None = None) -> Automation:
        if not name.strip() or not goal.strip():
            raise AutomationError("name and goal are required")
        if hour is not None and not 0 <= hour <= 23:
            raise AutomationError("hour must be 0-23 (HKT)")
        aid = uuid.uuid4().hex[:8]
        self._db.execute(
            "INSERT INTO automations(id, name, goal, hour, pre_approved, created_at) VALUES (?,?,?,?,?,?)",
            (aid, name.strip(), goal.strip(), hour, json.dumps(_validate(pre_approved or [])), time.time()),
        )
        return self.get(aid)  # type: ignore[return-value]

    def get(self, aid: str) -> Automation | None:
        r = self._db.execute("SELECT * FROM automations WHERE id=?", (aid,)).fetchone()
        if not r:
            return None
        last = self._db.execute(
            "SELECT started_at, status, summary, thread_id FROM automation_runs WHERE automation_id=? ORDER BY id DESC LIMIT 1", (aid,)
        ).fetchone()
        return Automation(r["id"], r["name"], r["goal"], r["hour"], json.loads(r["pre_approved"]), bool(r["enabled"]),
                          r["created_at"], dict(last) if last else None)

    def list(self) -> list[Automation]:
        return [self.get(r["id"]) for r in self._db.execute("SELECT id FROM automations ORDER BY created_at").fetchall()]  # type: ignore[misc]

    def set_enabled(self, aid: str, enabled: bool) -> bool:
        self._db.execute("UPDATE automations SET enabled=? WHERE id=?", (int(enabled), aid))
        return self.get(aid) is not None

    def delete(self, aid: str) -> bool:
        existed = self.get(aid) is not None
        self._db.execute("DELETE FROM automations WHERE id=?", (aid,))
        return existed

    def runs(self, aid: str, limit: int = 20) -> builtins.list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT * FROM automation_runs WHERE automation_id=? ORDER BY id DESC LIMIT ?", (aid, limit)
        ).fetchall()
        return [dict(r) | {"tool_calls": json.loads(r["tool_calls"])} for r in rows]

    def begin(self, aid: str, now: datetime) -> int | None:
        """Put a run on disk before its turn starts. None if this automation is already running."""
        cur = self._db.execute(
            "INSERT INTO automation_runs(automation_id, started_at, day, status) SELECT ?,?,?,'running'"
            " WHERE NOT EXISTS (SELECT 1 FROM automation_runs WHERE automation_id=? AND status='running')",
            (aid, now.timestamp(), now.date().isoformat(), aid))
        return cur.lastrowid if cur.rowcount == 1 else None

    def started(self, run_id: int, thread_id: str) -> None:
        self._db.execute("UPDATE automation_runs SET thread_id=? WHERE id=?", (thread_id, run_id))

    def withdraw(self, run_id: int) -> None:
        """The run was deferred: it never happened, so the automation stays due."""
        self._db.execute("DELETE FROM automation_runs WHERE id=?", (run_id,))

    def end(self, run_id: int, result: JobResult, tell: str | None = None) -> None:
        """Record how a run ended, together with the message that says so."""
        summary = (result.text if result.status == "done" else result.error) or result.text or ""
        with self._db.transaction():
            self._db.execute("UPDATE automation_runs SET status=?, thread_id=?, summary=?, tool_calls=? WHERE id=?",
                             (result.status, result.thread_id, summary[:2000], json.dumps(result.tool_calls, default=str), run_id))
            if tell:
                self.outbox.add(tell)

    def record(self, aid: str, result: JobResult, now: datetime) -> None:
        """A run that is already over."""
        if (run_id := self.begin(aid, now)) is not None:
            self.end(run_id, result)

    def running(self) -> builtins.list[dict[str, Any]]:
        return [dict(r) for r in self._db.execute(
            "SELECT r.id, r.thread_id, a.name FROM automation_runs r JOIN automations a ON a.id=r.automation_id"
            " WHERE r.status='running' ORDER BY r.id").fetchall()]

    def due(self, now: datetime) -> builtins.list[Automation]:
        """Enabled automations whose hour has arrived (HKT) and that have not been run, or begun, that day."""
        now = now.astimezone(HKT)
        out = []
        for a in self.list():
            if not a.enabled or a.hour is None or now.hour < a.hour:
                continue
            done = self._db.execute(
                "SELECT 1 FROM automation_runs WHERE automation_id=? AND day=? AND status IN ('running','done','error','interrupted') LIMIT 1",
                (a.id, now.date().isoformat()),
            ).fetchone()
            if not done:
                out.append(a)
        return out


class AutomationRunner:
    def __init__(self, store: AutomationStore, threads: ThreadStore, turns: TurnManager, usage: UsageTracker,
                 notifier: Notifier | None = None, clock: Callable[[], datetime] = lambda: datetime.now(HKT)) -> None:
        self.store, self.threads, self.turns, self.usage, self.clock = store, threads, turns, usage, clock
        self.notifier = notifier or Notifier()

    async def run(self, automation: Automation, force: bool = False, now: datetime | None = None) -> JobResult:
        """Run it once. The run belongs to the day it started on (``now``), also when it ends after midnight."""
        now = (now or self.clock()).astimezone(HKT)
        run_id = self.store.begin(automation.id, now)
        if run_id is None:
            return JobResult("deferred", error="it is already running")
        prompt = (
            f"This is an unattended automation named '{automation.name}'. No one is watching, so do exactly "
            f"this and nothing else, and finish with one or two sentences saying what you did:\n\n{automation.goal}"
        )
        try:  # a shutdown cancels this and leaves the row ``running`` for :meth:`recover`
            result = await run_job(
                self.threads, self.turns, self.usage, kind="automation", title=f"Automation: {automation.name}",
                prompt=prompt, pre_approved=automation.approvals(), force=force,
                on_start=lambda thread_id: self.store.started(run_id, thread_id),
            )
        except Exception as exc:
            log.exception("automation %s crashed", automation.id)
            result = JobResult("error", error=str(exc) or type(exc).__name__)
        if result.deferred:
            self.store.withdraw(run_id)  # it will be retried at the next tick
            return result
        outcome = result.text if result.status == "done" else f"failed: {redact(result.error or 'unknown error')}"
        self.store.end(run_id, result, f"Automation '{automation.name}': {outcome}")
        await self.store.outbox.deliver(self.notifier)
        return result

    def recover(self) -> int:
        """At startup, before the ticker: a run still ``running`` was cut off when the server went away. The first tick
        tells Mohit."""
        cut = self.store.running()
        for run in cut:
            did = self.turns.trace.job_acts(run["thread_id"]).ran if self.turns.trace and run["thread_id"] else []
            note = CUT_OFF + already_called(did)
            calls = [{"tool": name.removeprefix(ONI_PREFIX), "input": None} for name in did]
            self.store.end(run["id"], JobResult("interrupted", thread_id=run["thread_id"], error=note, tool_calls=calls),
                           f"Automation '{run['name']}' was cut off. {note}")
        return len(cut)

    async def run_due(self, now: datetime | None = None) -> list[str]:
        await self.store.outbox.deliver(self.notifier)
        ran = []
        now = now or self.clock()
        for a in self.store.due(now):
            result = await self.run(a, now=now)
            if not result.deferred:
                ran.append(a.id)
        return ran

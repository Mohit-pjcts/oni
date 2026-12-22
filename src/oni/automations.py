"""Unattended automations (v1 Phase 24), a deliberate, narrow exception to "sends always ask".

An automation is a goal prompt run daily (or on demand) with NO human present, optionally pre-approved to
perform specific send actions. Constraints, all enforced in code rather than by prompt:

* Pre-approval is only for ``send_imessage`` / ``send_email`` (:data:`oni.policy.PRE_APPROVABLE`), and only
  to the exact recipients listed on the automation (see :class:`oni.policy.PreApproval`).
* It applies only while the turn is CLEAN. If the automation reads an email or web page first, the turn is
  tainted and the send asks like any other; with nobody there, that approval times out and is denied.
* Automations are created, changed and run only through loopback-only REST endpoints (a standing permission
  must come from a human at the Mac), never through a model tool.
* Every run records which tools it called with what arguments (the after-the-fact review there is no
  before-the-fact review for), and notifies Mohit's own phone with the outcome.
* Runs on Haiku on the subscription, yielding to interactive use; no per-token spend.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from oni.config import get_settings
from oni.db import connect
from oni.jobs import JobResult, run_job
from oni.notify import Notifier, tell
from oni.policy import PRE_APPROVABLE, PreApproval
from oni.scheduler import HKT
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker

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

    def create(self, name: str, goal: str, hour: int | None = None, pre_approved: list[dict] | None = None) -> Automation:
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

    def runs(self, aid: str, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT * FROM automation_runs WHERE automation_id=? ORDER BY id DESC LIMIT ?", (aid, limit)
        ).fetchall()
        return [dict(r) | {"tool_calls": json.loads(r["tool_calls"])} for r in rows]

    def record(self, aid: str, result: JobResult, now: datetime) -> None:
        self._db.execute(
            "INSERT INTO automation_runs(automation_id, started_at, day, status, thread_id, summary, tool_calls) VALUES (?,?,?,?,?,?,?)",
            (aid, now.timestamp(), now.date().isoformat(), result.status, result.thread_id,
             (result.text or result.error or "")[:2000], json.dumps(result.tool_calls, default=str)),
        )

    def due(self, now: datetime) -> list[Automation]:
        """Enabled automations whose hour has arrived (HKT) and that have no run recorded for that day. A run recorded for a
        later day counts too: if the clock moves back, a day that was already handled is not run a second time."""
        now = now.astimezone(HKT)
        out = []
        for a in self.list():
            if not a.enabled or a.hour is None or now.hour < a.hour:
                continue
            done = self._db.execute(
                "SELECT 1 FROM automation_runs WHERE automation_id=? AND day>=? AND status IN ('done','error') LIMIT 1",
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
        prompt = (
            f"This is an unattended automation named '{automation.name}'. No one is watching, so do exactly "
            f"this and nothing else, and finish with one or two sentences saying what you did:\n\n{automation.goal}"
        )
        result = await run_job(
            self.threads, self.turns, self.usage, kind="automation", title=f"Automation: {automation.name}",
            prompt=prompt, pre_approved=automation.approvals(), force=force,
        )
        if result.deferred:
            return result  # not recorded: it will be retried at the next tick
        self.store.record(automation.id, result, now)
        outcome = result.text if result.status == "done" else f"failed: {result.error}"
        await tell(self.notifier, f"Automation '{automation.name}': {outcome}")
        return result

    async def run_due(self, now: datetime | None = None) -> list[str]:
        ran = []
        now = now or self.clock()
        for a in self.store.due(now):
            result = await self.run(a, now=now)
            if not result.deferred:
                ran.append(a.id)
        return ran

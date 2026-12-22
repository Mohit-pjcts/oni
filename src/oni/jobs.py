"""Run an unattended prompt as a visible background Thread (automations, the daily brief).

It goes through the same :class:`~oni.turns.TurnManager` as a chat turn, so the run shows up in the
dashboard (thread ``kind`` is ``automation``/``brief``, never shown as a chat), streams events, and
can be stopped. Jobs use Haiku and yield when the subscription is busy (PLAN decision 16) or while Claude is down
(:mod:`oni.outage`). While Claude is at its limit or signed out, a job Mohit asked for runs on Codex instead;
housekeeping (``failover=False``) waits for Claude.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from oni.engine.base import TurnRequest
from oni.events import not_approved
from oni.policy import ONI_PREFIX, PreApproval
from oni.threads import ThreadStore
from oni.turns import Busy, TurnManager
from oni.usage import UsageTracker


@dataclass
class JobResult:
    status: str  # done | deferred | error (an automation a restart cut off is recorded as "interrupted")
    text: str = ""
    thread_id: str | None = None
    error: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # every oni-tool the job actually called

    @property
    def deferred(self) -> bool:
        return self.status == "deferred"


async def run_job(
    threads: ThreadStore, turns: TurnManager, usage: UsageTracker, *, kind: str, title: str, prompt: str,
    pre_approved: tuple[PreApproval, ...] = (), allowlist: tuple[str, ...] | None = None, force: bool = False,
    on_start: Callable[[str], object] | None = None, failover: bool = True,
) -> JobResult:
    """``on_start`` gets the Thread id before the turn begins, for a caller that must know after a crash what ran."""
    if not force and (usage.should_defer_job() if failover else usage.should_defer_background()):
        return JobResult("deferred")
    thread = threads.create(title, kind=kind)
    if on_start:
        on_start(thread.id)
    try:
        run = turns.start(TurnRequest(thread.id, prompt, background=True, pre_approved=pre_approved, allowlist=allowlist,
                                      failover=failover, job=kind))
    except Busy:  # a brand-new thread cannot be busy; defensive
        return JobResult("error", error="thread busy", thread_id=thread.id)
    result = JobResult("error", thread_id=thread.id, error="the turn ended without a result")
    acted = blocked = False
    async for ev in run.stream():
        acted = acted or ev.type == "tool_use"
        if ev.type == "tool_use" and str(ev.data.get("name", "")).startswith(ONI_PREFIX):
            result.tool_calls.append({"tool": ev.data["name"].removeprefix(ONI_PREFIX), "input": ev.data.get("input")})
        elif ev.type == "result":
            if ev.data.get("is_error"):
                result.error = ev.data.get("text") or "engine reported an error"
            else:
                result.status, result.text, result.error = "done", ev.data.get("text", ""), None
        elif ev.type == "error":
            result.status, result.error = "error", ev.data.get("message")
            blocked = ev.data.get("kind") in ("rate_limit", "login")
    if result.status == "done" and (held := run.acts().unanswered):  # the turn ended well, but without doing its job
        result.status, result.error = "error", not_approved(held)
    if result.status == "error" and not acted and (blocked or (usage.outage is not None and usage.outage.state() is not None)):
        # No engine could run and nothing happened: not today's attempt, try again once one can. A job that had already
        # called a tool may have acted, so running it again could do things twice.
        result.status = "deferred"
    return result

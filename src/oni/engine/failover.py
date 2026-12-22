"""Failover: Codex answers while Claude cannot (PLAN Phase B, widened by Mohit on 2026-12-22).

Claude is the primary. If its turn ends because the plan is at its limit or the login has expired, that error is held back,
an ``engine_switch`` event is emitted, and the SAME message goes to Codex with the whole Oni-owned transcript, so nothing is
lost. If Claude had already done things, Codex is told exactly which calls ran and how they ended
(:class:`~oni.engine.base.Handover`), so nothing is done twice. While Claude is known to be blocked, turns go straight to
Codex. Claude takes the next turn back as soon as it works.

A crash of Claude is not handed over: the next turn may work, and hiding it would hide a bug. Nor is a turn that asked for
Claude only (``TurnRequest.failover``). There is one attempt on each engine, never a loop.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import datetime

from oni.engine.base import STOPPED, Engine, TurnRequest
from oni.engine.record import TurnRecord
from oni.events import Event
from oni.outage import LOGIN, RATE_LIMIT
from oni.policy import ONI_PREFIX
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

TAKES_OVER = (RATE_LIMIT, LOGIN)
REASON = {RATE_LIMIT: "usage limit reached", LOGIN: "login expired"}
STILL = {RATE_LIMIT: "usage limit still active", LOGIN: "login still expired"}
PROBE_S = 60  # with Mohit waiting, look this soon whether Claude's login works again


def _when(resets_at: int | None) -> str:
    """" until 18:00", with the day if it is not today."""
    if not resets_at:
        return ""
    at, now = datetime.fromtimestamp(resets_at), datetime.now()
    return f" until {at:%H:%M}" if at.date() == now.date() else f" until {at:%a %d %b, %H:%M}"


def _state(kind: str, resets_at: int | None, fix: str) -> str:
    return f"at its usage limit{_when(resets_at)}" if kind == RATE_LIMIT else f"signed out (run `{fix}` on the Mac)"


@dataclass
class _Message:
    """One message on its way through the engines."""

    stopped: bool = False  # Mohit pressed Stop, perhaps while neither engine had it
    engine: Engine | None = None  # the one that has it now
    over: bool = False  # its last event is out


class FailoverEngine:
    def __init__(self, primary: Engine, fallback: Engine, usage: UsageTracker) -> None:
        self.primary, self.fallback, self.usage = primary, fallback, usage
        self.name = primary.name
        self._messages: dict[str, _Message] = {}  # thread id -> the message it is answering
        usage.stand_in = True

    async def run_turn(self, request: TurnRequest) -> AsyncGenerator[Event]:
        message = self._messages[request.thread_id] = _Message()
        try:
            async with contextlib.aclosing(self._run(request, message)) as events:
                async for event in events:
                    message.over = message.over or event.type in ("result", "error")
                    yield event
        finally:
            if self._messages.get(request.thread_id) is message:  # not the next message's
                del self._messages[request.thread_id]

    async def _ask(self, engine: Engine, request: TurnRequest, message: _Message) -> AsyncGenerator[Event]:
        """One engine's turn, unless Mohit has pressed Stop before it began."""
        if message.stopped:
            yield Event("error", dict(STOPPED))
            return
        message.engine = engine
        async with contextlib.aclosing(engine.run_turn(request)) as events:
            async for event in events:
                yield event

    async def _run(self, request: TurnRequest, message: _Message) -> AsyncGenerator[Event]:
        if request.failover and (kind := self.usage.claude_blocked()):
            if kind == LOGIN and self.usage.outage is not None:
                self.usage.outage.probe_within(PROBE_S)
            resets_at = self.usage.snapshot.resets_at if kind == RATE_LIMIT else None
            async for event in self._switch(request, message, kind, STILL[kind], resets_at):
                yield event
            return

        did, held = TurnRecord(), None
        async for event in self._ask(self.primary, request, message):
            if request.failover and event.type == "error" and event.data.get("kind") in TAKES_OVER:
                held = event
            elif held is None:
                did.note(event)
                yield event
            elif not (event.type == "result" and event.data.get("is_error")):  # the failed attempt's own result
                yield event
        if held is None:
            return
        kind = held.data["kind"]
        log.warning("%s cannot go on (%s); %s takes over", self.primary.name, kind, self.fallback.name)
        request.user_recorded = True
        handover = did.handover()
        if handover.calls or handover.text:
            request.handover = handover
            # A standing yes covers one send, not a second one in other words after the first may have gone out.
            tried = {c.name.removeprefix(ONI_PREFIX) for c in handover.calls if c.outcome != "refused"}
            request.pre_approved = tuple(p for p in request.pre_approved if p.tool not in tried)
        async for event in self._switch(request, message, kind, REASON[kind], held.data.get("resets_at")):
            yield event

    async def _switch(self, request: TurnRequest, message: _Message, kind: str, reason: str, resets_at: int | None) -> AsyncGenerator[Event]:
        """Run the turn on the fallback. If that one is blocked too, say so for both, with when it gets better."""
        if not message.stopped:
            yield Event("engine_switch", {"from": self.primary.name, "to": self.fallback.name, "reason": reason, "resets_at": resets_at})
        async for event in self._ask(self.fallback, request, message):
            if event.type == "error" and event.data.get("kind") in TAKES_OVER:
                other, codex_resets = event.data["kind"], event.data.get("resets_at")
                soonest = min((t for t in (resets_at, codex_resets) if t), default=None)
                event = Event("error", {"kind": kind, "resets_at": soonest, "message": (
                    f"Neither engine can answer right now: Claude is {_state(kind, resets_at, 'claude auth login')}, "
                    f"and Codex is {_state(other, codex_resets, 'codex login')}.")})
            yield event

    def untaint(self, thread_id: str) -> int:
        """Whichever engine is running the turn has a gate to open."""
        return sum(engine.untaint(thread_id) for engine in (self.primary, self.fallback) if hasattr(engine, "untaint"))

    async def stop(self, thread_id: str) -> bool:
        message = self._messages.get(thread_id)
        if message is None or message.over:
            for engine in (self.primary, self.fallback):  # nothing to stop, but no card may stay open
                await engine.stop(thread_id)
            return False
        message.stopped = True  # also when no engine has it at this moment: the next one will not begin
        if message.engine is not None:
            await message.engine.stop(thread_id)
        return True

    async def warm(self, request: TurnRequest) -> bool:
        """Get the engine that will answer ready, when it has something to get ready."""
        engine = self.fallback if self.usage.claude_blocked() else self.primary
        return await engine.warm(request) if hasattr(engine, "warm") else False

    async def close(self) -> None:
        for engine in (self.primary, self.fallback):
            if close := getattr(engine, "close", None):
                await close()

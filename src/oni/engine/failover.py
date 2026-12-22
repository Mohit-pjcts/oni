"""Failover: continue a turn on a second engine when the first hits its usage limit (PLAN Phase B).

Claude is the primary. If its turn ends in a rate-limit error, the error is held back, an
``engine_switch`` event is emitted, and the SAME turn is re-run on the fallback (Codex) with the
user message already recorded, so nothing is duplicated and the new engine gets the whole Oni-owned
transcript (that is what "no context loss" means here). While the usage tracker still says the limit is
active, later turns go straight to the fallback instead of failing first. When the limit resets,
Claude takes the next turn back and replays the transcript the same way.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator

from oni.engine.base import Engine, TurnRequest
from oni.events import Event
from oni.usage import UsageTracker

log = logging.getLogger(__name__)


class FailoverEngine:
    def __init__(self, primary: Engine, fallback: Engine, usage: UsageTracker) -> None:
        self.primary, self.fallback, self.usage = primary, fallback, usage
        self.name = primary.name

    def _primary_blocked(self) -> bool:
        s = self.usage.snapshot
        return s.limited and (s.resets_at is None or s.resets_at > time.time())

    async def run_turn(self, request: TurnRequest) -> AsyncIterator[Event]:
        if self._primary_blocked() and not request.background:
            yield Event("engine_switch", {"from": self.primary.name, "to": self.fallback.name,
                                          "reason": "usage limit still active", "resets_at": self.usage.snapshot.resets_at})
            async for ev in self.fallback.run_turn(request):
                yield ev
            return

        held: Event | None = None
        async for ev in self.primary.run_turn(request):
            if ev.type == "error" and ev.data.get("kind") == "rate_limit":
                held = ev
                continue
            if held is not None and ev.type == "result" and ev.data.get("is_error"):
                continue  # the failed attempt's own result; the fallback produces the real one
            yield ev
        if held is None:
            return
        if request.background:  # unattended jobs wait for the limit to reset; the fallback is read-mostly
            yield held
            return

        log.warning("primary engine hit its usage limit; failing over to %s", self.fallback.name)
        yield Event("engine_switch", {"from": self.primary.name, "to": self.fallback.name,
                                      "reason": "usage limit reached", "resets_at": held.data.get("resets_at")})
        request.user_recorded = True
        async for ev in self.fallback.run_turn(request):
            yield ev

    def untaint(self, thread_id: str) -> int:
        return self.primary.untaint(thread_id) if hasattr(self.primary, "untaint") else 0

    async def stop(self, thread_id: str) -> bool:
        a = await self.primary.stop(thread_id)
        b = await self.fallback.stop(thread_id)
        return a or b

    async def warm(self, request: TurnRequest) -> bool:
        """Get the engine that will answer ready, when it has something to get ready."""
        engine = self.fallback if self._primary_blocked() else self.primary
        return await engine.warm(request) if hasattr(engine, "warm") else False

    async def close(self) -> None:
        for engine in (self.primary, self.fallback):
            if close := getattr(engine, "close", None):
                await close()

"""Detached turns: a turn keeps running if its client disconnects (phone sleeps, tab closes).

A :class:`TurnRun` buffers every event, so a client can attach at any point and replay from an
index, then follow live. One run per Thread at a time; a second start gets :class:`Busy`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from oni.engine.base import Engine, TurnRequest
from oni.events import Event
from oni.trace_store import TraceStore

log = logging.getLogger(__name__)

FINAL = {"result", "error"}


class Busy(Exception):
    """A turn is already running on this thread."""


@dataclass
class TurnRun:
    thread_id: str
    events: list[Event] = field(default_factory=list)
    finished: bool = False
    stopped: bool = False  # Mohit stopped it (not a failure)
    _cond: asyncio.Condition = field(default_factory=asyncio.Condition, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)

    async def publish(self, event: Event) -> None:
        async with self._cond:
            self.events.append(event)
            if event.type in FINAL:
                self.finished = True
            self._cond.notify_all()

    async def close(self) -> None:
        async with self._cond:
            self.finished = True
            self._cond.notify_all()

    def outcome(self) -> tuple[str, str]:
        """How a finished run ended: (``done`` | ``failed`` | ``stopped``, reason). Done needs a successful result and no
        error; silence is a failure."""
        if self.stopped:
            return "stopped", "stopped"
        for event in self.events:
            if event.type == "error" or (event.type == "result" and event.data.get("is_error")):
                return "failed", str(event.data.get("message") or event.data.get("text") or "the engine reported an error")
        if any(event.type == "result" for event in self.events):
            return "done", ""
        return "failed", "the turn ended without a result"

    def tools(self) -> list[str]:
        return [str(e.data.get("name", "")) for e in self.events if e.type == "tool_use"]

    async def stream(self, start: int = 0) -> AsyncIterator[Event]:
        """Yield buffered events from ``start``, then follow live until the run ends."""
        i = start
        while True:
            async with self._cond:
                await self._cond.wait_for(lambda: i < len(self.events) or self.finished)
                batch = self.events[i:]
                done = self.finished and i + len(batch) >= len(self.events)
            for event in batch:
                yield event
            i += len(batch)
            if done:
                return


class TurnManager:
    def __init__(self, engine: Engine, trace: TraceStore | None = None) -> None:
        self.engine = engine
        self.trace = trace
        self._runs: dict[str, TurnRun] = {}
        self._watchers: set[asyncio.Queue[tuple[str, Event]]] = set()  # the dashboard's live graphs

    def watch(self) -> asyncio.Queue[tuple[str, Event]]:
        """Subscribe to every event of every thread as it happens (typed turns, voice turns, automations alike)."""
        q: asyncio.Queue[tuple[str, Event]] = asyncio.Queue(maxsize=1000)
        self._watchers.add(q)
        return q

    def unwatch(self, q: asyncio.Queue[tuple[str, Event]]) -> None:
        self._watchers.discard(q)

    def _broadcast(self, thread_id: str, event: Event) -> None:
        for q in self._watchers:
            try:
                q.put_nowait((thread_id, event))
            except asyncio.QueueFull:  # a stalled watcher must never slow a turn: drop for it
                pass

    def run_for(self, thread_id: str) -> TurnRun | None:
        return self._runs.get(thread_id)

    def is_running(self, thread_id: str) -> bool:
        run = self._runs.get(thread_id)
        return bool(run and not run.finished)

    def active(self) -> list[str]:
        return [tid for tid, run in self._runs.items() if not run.finished]

    def start(self, request: TurnRequest) -> TurnRun:
        if self.is_running(request.thread_id):
            raise Busy(request.thread_id)
        run = TurnRun(request.thread_id)
        request.turn_id = request.turn_id or TraceStore.new_turn_id()  # known to the caller at once
        self._runs[request.thread_id] = run
        run.task = asyncio.create_task(self._drive(run, request))
        return run

    async def _drive(self, run: TurnRun, request: TurnRequest) -> None:
        turn_id = request.turn_id or TraceStore.new_turn_id()
        request.turn_id = turn_id
        if self.trace:
            self.trace.record_prompt(turn_id, request.thread_id, request.prompt)

        async def emit(event: Event) -> None:
            if self.trace:
                self.trace.record(turn_id, request.thread_id, event)
            self._broadcast(request.thread_id, event)
            await run.publish(event)

        try:
            async for event in self.engine.run_turn(request):
                await emit(event)
        except asyncio.CancelledError:
            await emit(Event("error", {"message": "turn cancelled", "kind": "cancelled"}))
            raise
        except Exception as exc:
            log.exception("turn failed")
            await emit(Event("error", {"message": str(exc), "kind": "engine"}))
        finally:
            await run.close()

    async def stop(self, thread_id: str) -> bool:
        """Mohit's Stop. Marked before asking the engine, because the turn can end while the request is on its way."""
        run = self._runs.get(thread_id) if self.is_running(thread_id) else None
        if run:
            run.stopped = True
        stopped = await self.engine.stop(thread_id)
        if run and not stopped:  # nothing was interrupted: the turn goes on and ends in its own way
            run.stopped = False
        return stopped

    async def shutdown(self, timeout: float = 10.0) -> None:
        """The server is going down: cut every running turn off. Cancelled rather than stopped, so no half answer is
        stored as a reply and the next start reports the turn as interrupted, the same as after a crash."""
        tasks = [run.task for run in self._runs.values() if run.task and not run.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)

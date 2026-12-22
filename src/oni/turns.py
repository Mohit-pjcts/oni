"""Detached turns: a turn keeps running if its client disconnects (phone sleeps, tab closes).

A :class:`TurnRun` buffers every event, so a client can attach at any point and replay from an
index, then follow live. The words of a block while it is being written are the exception: only a client that
is attached at that moment gets them (``events.LIVE_ONLY``). One run per Thread at a time; a second start gets
:class:`Busy`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from oni.engine.base import STOPPED, Engine, TurnRequest
from oni.events import LIVE_ONLY, MUST_ARRIVE, Acts, Event, acts
from oni.fanout import Watcher
from oni.token_log import TokenLog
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
    begun: bool = False  # the engine has it
    _cond: asyncio.Condition = field(default_factory=asyncio.Condition, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)
    _followers: list[deque[Event]] = field(default_factory=list, repr=False)  # what each attached client has yet to read

    async def publish(self, event: Event) -> None:
        async with self._cond:
            if event.type not in LIVE_ONLY:
                self.events.append(event)
            for unread in self._followers:
                unread.append(event)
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

    def acts(self) -> Acts:
        return acts((e.type, e.data) for e in self.events)

    async def stream(self, start: int = 0) -> AsyncIterator[Event]:
        """Yield buffered events from ``start``, then follow live until the run ends."""
        unread = deque(self.events[start:])
        self._followers.append(unread)
        try:
            while True:
                async with self._cond:
                    while not unread and not self.finished:
                        await self._cond.wait()
                    if not unread:
                        return
                    batch = list(unread)
                    unread.clear()
                for event in batch:
                    yield event
        finally:
            self._followers = [f for f in self._followers if f is not unread]


class TurnManager:
    def __init__(self, engine: Engine, trace: TraceStore | None = None, tokens: TokenLog | None = None) -> None:
        self.engine = engine
        self.trace = trace
        self.tokens = tokens
        self._runs: dict[str, TurnRun] = {}
        self._watchers: set[Watcher[tuple[str, Event]]] = set()  # the dashboard's live graphs

    def watch(self) -> Watcher[tuple[str, Event]]:
        """Subscribe to every event of every thread as it happens (typed turns, voice turns, automations alike)."""
        q: Watcher[tuple[str, Event]] = Watcher(1000)
        self._watchers.add(q)
        return q

    def unwatch(self, q: Watcher[tuple[str, Event]]) -> None:
        self._watchers.discard(q)

    def _broadcast(self, thread_id: str, event: Event) -> None:
        for q in self._watchers:
            q.offer((thread_id, event), must=event.type in MUST_ARRIVE, half=event.type in LIVE_ONLY)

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
        engine = self.engine.name

        def books(keep: Callable[[TraceStore], None]) -> None:
            """The trace is Oni's memory of the turn, not a part of it: a full disk must not cost Mohit the answer."""
            try:
                if self.trace:
                    keep(self.trace)
            except Exception:
                log.exception("could not record turn %s", turn_id)

        async def emit(event: Event) -> None:
            books(lambda trace: trace.record(turn_id, request.thread_id, event))
            self._broadcast(request.thread_id, event)
            await run.publish(event)

        books(lambda trace: trace.record_prompt(turn_id, request.thread_id, request.prompt))
        try:
            if run.stopped:  # before the engine had even begun
                await emit(Event("error", dict(STOPPED)))
                return
            run.begun = True
            async with contextlib.aclosing(self.engine.run_turn(request)) as events:
                async for event in events:
                    if event.type == "turn_started":  # after a failover the second engine says its own name
                        engine = event.data.get("engine", engine)
                    elif event.type == "result" and self.tokens:
                        try:
                            self.tokens.turn(request, engine, event.data)
                        except Exception:  # like the trace: counting must not cost Mohit the answer
                            log.exception("could not count what turn %s used", turn_id)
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
        if run and not run.begun:
            return True
        if run and not stopped:  # it had already answered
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
        if close := getattr(self.engine, "close", None):  # an engine may keep processes for the next message
            await close()

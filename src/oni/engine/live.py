"""Claude processes kept alive between the messages of one session.

Starting the Claude CLI costs one to two seconds before the model is even asked. A Space's session therefore keeps its
process for a while, and its next message goes to the same one.

What keeps sessions apart: a process belongs to one Thread, and holds no gate of its own. The CLI gets its callbacks once,
at the start, so what it gets here only forwards to the options of the turn that is running NOW (:class:`LiveProcess`).
Every turn still builds its own taint state, approvals and trusted sources, exactly as with a process per turn. Outside a
turn every tool is refused. Whatever is fixed at the start (model, folder, Space header, prompt, tools) is compared before
each turn, and a difference means a new process.

A process can also be started before it is needed, for a session that will go on or for one that does not exist yet. The
second kind has no Thread and has never been asked anything, so there is nothing in it to carry over: the first new session
it fits takes it, and from then on it is that Thread's.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    UserMessage,
)

from oni.engine.base import NEW, to_the_end

log = logging.getLogger(__name__)

IDLE_S = 600.0  # a conversation that pauses longer than this starts a new process
MAX_IDLE = 3  # processes waiting for a next message; the one that waited longest goes first
CLOSE_S = 20.0  # the SDK's own worst case for ending a process
NO_TURN = "No turn is running, so nothing may act."
_END = object()


def fixed_part(options: ClaudeAgentOptions) -> dict[str, Any]:
    """Everything a running process cannot change any more. Compared whole, so a new option can never be forgotten here."""
    fixed = {f.name: getattr(options, f.name) for f in dataclasses.fields(options)}
    fixed["resume"] = None  # the session id is compared on its own
    fixed["can_use_tool"] = options.can_use_tool is not None
    fixed["hooks"] = {event: [(m.matcher, m.timeout, len(m.hooks)) for m in matchers] for event, matchers in (options.hooks or {}).items()}
    fixed["day"] = datetime.now().date()  # the CLI tells the model today's date when it starts
    return fixed


class LiveProcess:
    """One Claude process and the one task that starts, reads and ends it (the SDK wants all three in the same task)."""

    def __init__(self, factory: Callable[..., Any], options: ClaudeAgentOptions) -> None:
        self.fixed = fixed_part(options)
        self.session_id = options.resume  # the session it holds; a new one is known after its first answer
        self.turns = 0
        self.client: Any = None
        self.spoiled = False  # it said something nobody asked for, or a turn went wrong: never use it again
        self._turn = options  # the options of the running turn, or of the latest one
        self._active = False
        self._inbox: asyncio.Queue[Any] = asyncio.Queue()
        self._ready = asyncio.Event()
        self._timer: asyncio.TimerHandle | None = None
        self._task = asyncio.create_task(self._own(factory, self._forwarding(options)))

    # ------------------------------------------------------------ the CLI's callbacks

    def _forwarding(self, options: ClaudeAgentOptions) -> ClaudeAgentOptions:
        async def can_use_tool(name, tool_input, context):
            if not self._active or self._turn.can_use_tool is None:
                return PermissionResultDeny(message=NO_TURN)
            return await self._turn.can_use_tool(name, tool_input, context)

        def forward(event: str, matcher: int, index: int):
            async def hook(input_data, tool_use_id, context):
                if event == "PreToolUse" and not self._active:
                    return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                                   "permissionDecisionReason": NO_TURN}}
                # A result that arrives late still taints: it goes to the turn that asked for it.
                hooks: dict[Any, Any] = self._turn.hooks or {}
                return await hooks[event][matcher].hooks[index](input_data, tool_use_id, context)
            return hook

        hooks = {event: [dataclasses.replace(m, hooks=[forward(event, i, j) for j in range(len(m.hooks))])
                         for i, m in enumerate(matchers)] for event, matchers in (options.hooks or {}).items()}
        return dataclasses.replace(options, hooks=hooks, can_use_tool=can_use_tool if options.can_use_tool else None)

    # ------------------------------------------------------------ the process

    async def _own(self, factory: Callable[..., Any], options: ClaudeAgentOptions) -> None:
        end: Any = _END
        try:
            async with factory(options=options) as client:
                self.client = client
                self._ready.set()
                async for msg in client.receive_messages():
                    if self._active:
                        self._inbox.put_nowait(msg)
                        self._active = not isinstance(msg, ResultMessage)
                    elif isinstance(msg, (AssistantMessage, UserMessage, StreamEvent, ResultMessage)):
                        self.spoiled = True  # its next answer could be to something else
        except Exception as exc:  # noqa: BLE001 - whoever is waiting for an answer reports it
            end = exc
        finally:
            self._active = False
            self.spoiled = True
            self._ready.set()
            self._inbox.put_nowait(end)

    async def ask(self, prompt: str | AsyncIterator[dict[str, Any]], options: ClaudeAgentOptions) -> AsyncIterator[Any]:
        """Send one message and yield what comes back, up to and including its result. Ends early if the process does."""
        self.rest(None)
        await self._ready.wait()
        if not self.gone:
            self._turn, self._active, self.turns = options, True, self.turns + 1
            await self.client.query(prompt)
        while (msg := await self._inbox.get()) is not _END:
            if isinstance(msg, Exception):
                raise msg
            yield msg
            if isinstance(msg, ResultMessage):
                self.session_id = msg.session_id
                return

    @property
    def asking(self) -> bool:
        """A message is with the CLI and its answer is not complete yet: only then can the CLI be interrupted."""
        return self._active

    @property
    def gone(self) -> bool:
        """The process has ended, or is ending."""
        return self._task.done() or not self._inbox.empty()

    def fits(self, options: ClaudeAgentOptions) -> bool:
        """Can this process take the turn these options describe, as if it had been started for it? One that has been asked
        something belongs to that session; without a session to resume, only one that never was will do."""
        return (not self.spoiled and not self._active and options.resume == self.session_id
                and (options.resume is not None or self.turns == 0) and self.fixed == fixed_part(options))

    def rest(self, expired: Callable[[], Any] | None, after: float | None = None) -> None:
        """Call ``expired`` when nobody has asked anything for a while (``None``: it is needed again)."""
        if self._timer:
            self._timer.cancel()
        self._timer = asyncio.get_running_loop().call_later(IDLE_S if after is None else after, expired) if expired else None

    async def close(self) -> None:
        """End the process and wait until it has. Safe to call more than once."""
        self.rest(None)
        self.spoiled = True
        if not self._task.done() and not self._task.cancelling():  # a second cancel would interrupt the SDK's own clean-up
            self._task.cancel()
        waiting = asyncio.create_task(asyncio.wait([self._task], timeout=CLOSE_S))
        await to_the_end(waiting)
        if not self._task.done():
            log.warning("a Claude process did not end within %.0f s", CLOSE_S)


class LiveProcesses:
    """The processes waiting for their session's next message, at most one per Thread, and at most one in all that was
    started on a guess and has not been asked anything yet."""

    def __init__(self) -> None:
        self._idle: dict[str, LiveProcess] = {}  # in the order they came to rest
        self._closing: dict[asyncio.Task, str] = {}  # what is being ended, and for which Thread

    async def take(self, thread_id: str, options: ClaudeAgentOptions | None) -> LiveProcess | None:
        """The Thread's process if it fits this turn (``None``: this turn wants none). One that does not fit is ended
        first: two processes must never write to the same session. A session that begins takes the one kept for that."""
        if (process := self._idle.pop(thread_id, None)) is not None:
            if options is not None and process.fits(options):
                process.rest(None)
                return process
            await process.close()
        if ending := [task for task, owner in self._closing.items() if owner == thread_id]:
            await asyncio.wait(ending)
        if options is not None and self.ready_for_new(options):
            process = self._idle.pop(NEW)
            process.rest(None)
            return process
        return None

    def ready_for_new(self, options: ClaudeAgentOptions) -> bool:
        """Does a process wait that a new session with these options could take?"""
        return (process := self._idle.get(NEW)) is not None and options.resume is None and process.fits(options)

    def __contains__(self, thread_id: str) -> bool:
        return thread_id in self._idle

    def keep(self, thread_id: str, process: LiveProcess) -> None:
        if process.turns == 0:  # a new guess replaces the last one
            for other, guess in [(t, p) for t, p in self._idle.items() if p.turns == 0]:
                self._drop(other, guess)
        self._idle[thread_id] = process
        process.rest(lambda: self._drop(thread_id, process))
        while len(self._idle) > MAX_IDLE:
            oldest = next(iter(self._idle))
            self._drop(oldest, self._idle[oldest])

    def _drop(self, thread_id: str, process: LiveProcess) -> None:
        if self._idle.get(thread_id) is process:
            del self._idle[thread_id]
        task = asyncio.create_task(process.close())
        self._closing[task] = thread_id
        task.add_done_callback(lambda done: self._closing.pop(done, None))

    async def close(self) -> None:
        for thread_id, process in list(self._idle.items()):
            self._drop(thread_id, process)
        await asyncio.gather(*self._closing, return_exceptions=True)

"""The engine seam: what Claude (:mod:`oni.engine.claude`) and Codex (:mod:`oni.engine.codex`) both implement.

An engine takes a prompt for a Thread and yields :class:`~oni.events.Event` objects. It
must not know about HTTP, the dashboard or the CLI; those only consume events.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from oni.events import Event
from oni.policy import PreApproval

NEW = ""  # in place of a Thread's id, when an engine is asked to get ready for a session that does not exist yet


@dataclass
class DoneCall:
    """One tool call an engine made before it had to stop."""

    name: str
    input: Any
    # worked | failed (it reported an error, and may have run all the same) | refused (it never ran) | unknown (no answer came)
    outcome: str = "unknown"
    said: str = ""  # the start of the result


@dataclass
class Handover:
    """What the first engine did for a message before it could not go on, so the second one does none of it again."""

    calls: list[DoneCall] = field(default_factory=list)
    text: str = ""  # what it had already written to Mohit


@dataclass
class TurnRequest:
    """One user turn to run on a Thread."""

    thread_id: str
    prompt: str
    model: str | None = None  # engine-specific alias, e.g. "sonnet" or "haiku"
    background: bool = False  # background jobs use a cheaper model and yield to live use
    pre_approved: tuple[PreApproval, ...] = ()  # unattended automations only; see policy.PreApproval
    allowlist: tuple[str, ...] | None = None  # restrict the turn to these oni-tools (read-only jobs)
    user_recorded: bool = False  # the user message is already in the transcript (set on failover)
    # ---- Spaces (docs/plans/spaces.md) ----
    space: str | None = None  # the Space this session belongs to; oni-tools routes media by it
    cwd: str | None = None  # working directory for the turn: the Space's ``<files>/Oni/`` folder
    preamble: str | None = None  # context for a fresh session: profile pointer, Space brief, Now, last turns
    channel: str | None = None  # where the message came from: dashboard, talk, cli, phone, job
    turn_id: str | None = None  # set by the TurnManager so the transcript and trace share one id
    user_message_id: int | None = None  # set once the user message is recorded (replies point at it)
    job: str | None = None  # the kind of background work (brief, automation, sweep), None for a conversation
    failover: bool = True  # False: housekeeping that waits for Claude instead of using the second engine
    handover: Handover | None = None  # what another engine already did for this message (set on failover)
    carry: str = ""  # what take_carryover() took out of the store for this message, for the second engine too
    note: str = ""  # what an engine left in the store about its unfinished turn (engine.record.leave_note)


def record_user(threads, thread_id: str, request: TurnRequest) -> None:
    """Append the user message once, even across a failover."""
    if not request.user_recorded:
        request.user_message_id = threads.append(
            thread_id, "user", request.prompt, channel=request.channel, turn_id=request.turn_id
        )
        request.user_recorded = True


def take_carryover(threads, thread, request: TurnRequest) -> str:
    """Exchanges this session has not seen (re-filed into it, or cut off), as a context block. Consumed: the request keeps
    them, for a second engine and for a turn that never gets to pass them on. What the first engine noted about this same
    message is dropped, because the handover says it."""
    if waiting := getattr(thread, "carryover", None):
        threads.set_carryover(thread.id, None)
        if request.note:
            waiting = waiting.replace(request.note, "").strip()
        request.carry = "\n\n".join(t for t in (request.carry, waiting) if t)
    if not request.carry:
        return ""
    return "Also part of this conversation (moved here, or cut off), for context:\n\n" + request.carry + "\n\n---\n"


STOPPED = {"kind": "cancelled", "message": "stopped"}
DONE: Any = object()  # what an engine's queue holds after the last event


async def follow(task: asyncio.Task[None], queue: asyncio.Queue[Any], stopped: Callable[[], bool]) -> AsyncGenerator[Event]:
    """Yield what the task puts into the queue until the task is over, and end it if nobody listens any more. The end is
    told by the task itself, not by its code: a task that is cancelled before its first step never runs any."""
    task.add_done_callback(lambda _: queue.put_nowait(DONE))
    said_how = False
    try:
        while (event := await queue.get()) is not DONE:
            said_how = said_how or event.type in ("result", "error")
            yield event
        if not said_how:
            yield Event("error", dict(STOPPED) if stopped() else {"kind": "engine", "message": "the turn ended without a word"})
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def to_the_end(task: asyncio.Task[Any]) -> None:
    """Wait until a clean-up is over, also when the waiting itself is cancelled (Stop, and then the server goes down).
    Cut short, it would leave a process running that nobody knows any more."""
    cancelled = False
    while not task.done():
        try:
            await asyncio.wait([task])
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError


@runtime_checkable
class Engine(Protocol):
    """A model runtime."""

    name: str

    def run_turn(self, request: TurnRequest) -> AsyncGenerator[Event]:
        """Run the turn, yielding events until a ``result`` or ``error`` event."""
        ...

    async def stop(self, thread_id: str) -> bool:
        """End the running turn. Binding from the moment the turn was asked for: True means it does nothing more, whatever
        it was doing. False means there was nothing to stop, or that it had already answered."""
        ...

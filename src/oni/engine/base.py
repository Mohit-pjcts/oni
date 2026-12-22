"""The engine seam: what Claude (:mod:`oni.engine.claude`) and Codex (:mod:`oni.engine.codex`) both implement.

An engine takes a prompt for a Thread and yields :class:`~oni.events.Event` objects. It
must not know about HTTP, the dashboard or the CLI; those only consume events.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from oni.events import Event
from oni.policy import PreApproval


@dataclass
class DoneCall:
    """One tool call an engine made before it had to stop."""

    name: str
    input: Any
    outcome: str = "unknown"  # worked | failed | refused (the gate held it back, it never ran) | unknown (may have run)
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


def record_user(threads, thread_id: str, request: TurnRequest) -> None:
    """Append the user message once, even across a failover."""
    if not request.user_recorded:
        request.user_message_id = threads.append(
            thread_id, "user", request.prompt, channel=request.channel, turn_id=request.turn_id
        )
        request.user_recorded = True


def take_carryover(threads, thread) -> str:
    """Exchanges this session has not seen (re-filed into it, or cut off by a restart), as a context block (consumed)."""
    if not getattr(thread, "carryover", None):
        return ""
    threads.set_carryover(thread.id, None)
    return ("Also part of this conversation (moved here, or cut off by a restart), for context:\n\n" + thread.carryover + "\n\n---\n")


@runtime_checkable
class Engine(Protocol):
    """A model runtime."""

    name: str

    def run_turn(self, request: TurnRequest) -> AsyncIterator[Event]:
        """Run the turn, yielding events until a ``result`` or ``error`` event."""
        ...

    async def stop(self, thread_id: str) -> bool:
        """Interrupt a running turn. Returns False if nothing was running."""
        ...

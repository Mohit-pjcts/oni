"""The engine seam. Claude implements it now; a Codex engine slots in later (Phase B).

An engine takes a prompt for a Thread and yields :class:`~oni.events.Event` objects. It
must not know about HTTP, the dashboard or the CLI; those only consume events.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from oni.events import Event
from oni.policy import PreApproval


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

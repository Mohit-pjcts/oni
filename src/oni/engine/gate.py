"""The gate every tool call passes, whichever engine asks (PLAN decision 7).

:mod:`oni.policy` holds the rules as pure functions; this is the one place that applies them to a running turn: it refuses,
or asks Mohit and waits, before a call, and taints the session after one. Both engines call it, so a rule cannot hold for
Claude and be missing for Codex.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from oni.approvals import ApprovalBroker
from oni.events import Event
from oni.policy import UNTRUSTED_BUILTINS, TurnState, decide, taint_reason
from oni.spaces import TrustedSources
from oni.threads import ThreadStore
from oni.tools.stage_tools import final_screen_input

# Quarantine: only the researcher may touch the web, because web text can carry a stranger's instructions.
NO_WEB = ("The main agent has no web access. Delegate this to the `researcher` subagent and use its summary.")
DECLINED = "Mohit declined this action."

Emit = Callable[[Event], Awaitable[None]]


@dataclass
class Ruling:
    """The gate's answer for one call. ``input`` is what the call must run with: approving can pin the arguments."""

    allowed: bool
    message: str = ""  # why not, for the model
    input: dict[str, Any] | None = None  # None: as the model gave it


class Gate:
    """One turn's gate. ``agent`` is the id of the subagent that calls, or None for the main agent."""

    def __init__(self, state: TurnState, approvals: ApprovalBroker, threads: ThreadStore, emit: Emit, trusted: TrustedSources) -> None:
        self.state, self.approvals, self.threads, self.emit, self.trusted = state, approvals, threads, emit, trusted

    @staticmethod
    def quarantined(tool: str, agent: str | None) -> bool:
        """True for a web tool in the main agent's hands."""
        return tool in UNTRUSTED_BUILTINS and not agent

    async def before(self, tool: str, tool_input: dict[str, Any], agent: str | None = None) -> Ruling:
        """Decide on a call that is about to run. Waits for Mohit when the rules say to ask."""
        if self.quarantined(tool, agent):
            return Ruling(False, NO_WEB)
        decision = decide(tool, tool_input, self.state)
        if decision.kind == "allow":
            return Ruling(True)
        if decision.kind == "deny":
            return Ruling(False, decision.reason)
        if tool.endswith("iphone_confirm"):
            # Show what Stage itself says the final screen is, and pin the approval to that exact screen.
            try:
                tool_input = await final_screen_input(tool_input)
            except Exception as exc:  # noqa: BLE001 - fail closed: if the screen cannot be shown, the tap must not happen
                return Ruling(False, f"Cannot confirm: {exc}")
        approved = await self.approvals.request(
            self.state.thread_id,
            tool,
            tool_input,
            decision.reason,
            self.emit,
            voice_approvable=decision.voice_approvable,
            taint_only=decision.taint_only,
        )
        return Ruling(True, input=tool_input) if approved else Ruling(False, DECLINED)

    async def after(self, tool: str, tool_input: dict[str, Any] | None, response: Any, agent: str | None = None) -> None:
        """Taint the session if this result is raw untrusted content. Call before the model sees the result."""
        if agent:  # a quarantine reader: its raw reads stay isolated
            return
        reason = taint_reason(tool, tool_input, response=response, trusted=self.trusted)
        if reason:
            first = self.state.mark(reason)
            self.threads.add_taint(self.state.thread_id, reason)  # taint lasts for the session, not the turn
            if first:
                await self.emit(Event("taint", {"tool": tool, "reason": reason}))

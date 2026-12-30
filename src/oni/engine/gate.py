"""The gate every tool call passes, whichever engine asks (PLAN decision 7).

:mod:`oni.policy` holds the rules as pure functions; this is the one place that applies them to a running turn: it refuses,
or asks Mohit and waits, before a call, and taints the session after one. Both engines call it, so a rule cannot hold for
Claude and be missing for Codex.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from oni import own_code, skills
from oni.approvals import Answer, ApprovalBroker
from oni.engine import sandbox
from oni.events import Event
from oni.policy import (
    ONI_PREFIX,
    POSSIBLE_GUEST_EMAIL,
    QUIET_WEB,
    SECOND_RESEARCHER,
    UNTRUSTED_BUILTINS,
    WRITE_BUILTINS,
    Decision,
    TurnState,
    changes_trusted_note,
    decide,
    not_for_researcher,
    opens_browser,
    taint_reason,
)
from oni.protected import real
from oni.threads import ThreadStore
from oni.tools.mac_tools.calendar import calendar_event_has_guests
from oni.tools.stage_tools import final_screen_input
from oni.trusted import TrustedLedger

# Quarantine: only the researcher may touch the web, because web text can carry a stranger's instructions.
NO_WEB = ("The main agent has no web access. Delegate this to the `researcher` subagent and use its summary.")

Emit = Callable[[Event], Awaitable[None]]


@dataclass
class Ruling:
    """The gate's answer for one call. ``input`` is what the call must run with: approving can pin the arguments."""

    allowed: bool
    message: str = ""  # why not, for the model
    input: dict[str, Any] | None = None  # None: as the model gave it


class Gate:
    """One turn's gate. ``agent`` is the id of the subagent that calls, or None for the main agent."""

    def __init__(self, state: TurnState, approvals: ApprovalBroker, threads: ThreadStore, emit: Emit, ledger: TrustedLedger) -> None:
        self.state, self.approvals, self.threads, self.emit, self.ledger = state, approvals, threads, emit, ledger
        self.trusted = ledger.believed()

    @staticmethod
    def quarantined(tool: str, agent: str | None) -> bool:
        """True for a web tool in the main agent's hands."""
        return tool in UNTRUSTED_BUILTINS and not agent

    def refuses(self, tool: str, tool_input: dict[str, Any], agent: str | None = None) -> str | None:
        """Why this call may not run at all, or None. Asks nobody, so it can look at every call, also one an engine would
        not have asked about."""
        if self.state.stopped:
            return Answer.STOPPED.value
        if self.quarantined(tool, agent):
            return NO_WEB
        if agent and (why := not_for_researcher(tool, tool_input)):
            return why
        if tool == "Bash" and (why := sandbox.missing()):
            return why
        decision = decide(tool, tool_input, self.state)
        if tool in WRITE_BUILTINS and self.state.tainted and decision.kind != "deny":
            own_code.mark_outside(real(str(tool_input.get("file_path") or tool_input.get("notebook_path") or ""), self.state.cwd))
        return decision.reason if decision.kind == "deny" else None

    def would_ask(self, tool: str, tool_input: dict[str, Any]) -> bool:
        """Does this call wait for Mohit?"""
        return decide(tool, tool_input, self.state).kind == "ask"

    async def before(self, tool: str, tool_input: dict[str, Any], agent: str | None = None, call: str | None = None,
                     ask: str | None = None) -> Ruling:
        """Decide on a call that is about to run. Waits for Mohit when the rules say to ask, or when ``ask`` gives a reason
        of the engine's own."""
        if why := self.refuses(tool, tool_input, agent):
            return Ruling(False, why)
        apple_guests = None
        if tool.removeprefix(ONI_PREFIX) in POSSIBLE_GUEST_EMAIL:
            apple_guests = await asyncio.to_thread(calendar_event_has_guests, str(tool_input.get("event_id") or ""))
        if self.state.stopped:
            return Ruling(False, Answer.STOPPED.value)
        decision = decide(tool, tool_input, self.state, apple_guests=apple_guests)
        if ask:
            decision = Decision("ask", f"{ask} {decision.reason}".strip(), taint_only=decision.taint_only)
        if decision.kind == "allow":
            if not self.state.told_quiet and opens_browser(tool, tool_input):
                self.state.told_quiet = True
                return Ruling(False, QUIET_WEB)
            return Ruling(True)
        if tool.endswith("iphone_confirm"):
            # Show what Stage itself says the final screen is, and pin the approval to that exact screen.
            try:
                tool_input = await final_screen_input(tool_input)
            except Exception as exc:  # noqa: BLE001 - fail closed: if the screen cannot be shown, the tap must not happen
                return Ruling(False, f"Cannot confirm: {exc}")
        if tool == f"{ONI_PREFIX}save_skill" and (scripts := tool_input.get("scripts")):
            try:  # what he approves is what he sees, not a path to it
                tool_input = {**tool_input, "steps": skills.with_scripts(str(tool_input.get("steps") or ""), scripts), "scripts": []}
            except ValueError as exc:
                return Ruling(False, f"Not saved: {exc}")
        answer = await self.approvals.request(
            self.state.thread_id,
            tool,
            tool_input,
            decision.reason,
            self.emit,
            voice_approvable=decision.voice_approvable,
            taint_only=decision.taint_only,
            call=call,
        )
        if self.state.stopped:  # approved and stopped in the same moment: Stop wins
            return Ruling(False, Answer.STOPPED.value)
        self.state.leave_it = self.state.leave_it or not answer
        return Ruling(True, input=tool_input) if answer else Ruling(False, answer.value)

    def read_outside(self) -> None:
        """The researcher read the web. Its summary taints nothing, but a skill made of it is Mohit's to accept."""
        if not self.state.outside:
            self.state.outside = True
            self.threads.mark_outside(self.state.thread_id)

    async def after(self, tool: str, tool_input: dict[str, Any] | None, response: Any, agent: str | None = None, ok: bool = True) -> None:
        """Taint the session if this result is raw untrusted content. Call before the model sees the result, also when the
        call failed: a command that ends in an error has printed the page all the same."""
        if agent:  # a quarantine reader: its raw reads stay isolated
            if tool in UNTRUSTED_BUILTINS:
                self.read_outside()
            return
        self.state.tried.append(tool)
        if tool == SECOND_RESEARCHER:
            self.read_outside()
        if "delivery unknown" in str(response).lower():
            self.state.leave_it = True
        if ok and changes_trusted_note(tool, tool_input or {}, self.state.cwd):  # only possible with Mohit's click
            self.ledger.approve_named_in("\n".join(str(v) for v in (tool_input or {}).values()))
        reason = taint_reason(tool, tool_input, response=response, trusted=self.trusted)
        if reason:
            first = self.state.mark(reason)
            self.threads.add_taint(self.state.thread_id, reason)  # taint lasts for the session, not the turn
            if first:
                await self.emit(Event("taint", {"tool": tool, "reason": reason}))

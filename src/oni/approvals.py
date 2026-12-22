"""Approval broker: pauses a turn until a human clicks Approve or Deny.

A gate calls :meth:`ApprovalBroker.request`, which publishes an ``approval_request``
event on the turn's stream and awaits an ``asyncio.Future``. The server's
``POST /approvals/{id}`` resolves it. Unanswered requests auto-deny after a timeout so a
forgotten prompt can never leave a turn hanging forever.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from oni.events import Event

DEFAULT_TIMEOUT_S = 30 * 60


class Answer(Enum):
    """How an approval ended. True only for an explicit Approve, so ``if await broker.request(...)`` is safe. The value is
    what the model is told when the action did not run: "declined" when nobody was there would be a lie."""

    APPROVED = ""
    DECLINED = "Mohit declined this action."
    TIMED_OUT = ("Nobody answered the approval request in time, so this did not run. Mohit did not decline it: he was "
                 "probably away. Do not try it again or go another way now; tell him what is waiting for his yes.")
    STOPPED = "Mohit stopped this turn, so this did not run."

    def __bool__(self) -> bool:
        return self is Answer.APPROVED


@dataclass
class PendingApproval:
    id: str
    thread_id: str
    tool: str
    input: dict[str, Any]
    reason: str
    future: asyncio.Future[Answer] = field(repr=False)
    taint_only: bool = False


class ApprovalBroker:
    """Registry of pending approvals, shared by the engine and the HTTP layer."""

    def __init__(self, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self._pending: dict[str, PendingApproval] = {}
        self._timeout_s = timeout_s

    def pending(self) -> list[PendingApproval]:
        return list(self._pending.values())

    async def request(
        self,
        thread_id: str,
        tool: str,
        tool_input: dict[str, Any],
        reason: str,
        emit: Callable[[Event], Awaitable[None]],
        voice_approvable: bool = False,
        taint_only: bool = False,
        call: str | None = None,
        wait_forever: bool = False,
    ) -> Answer:
        """Ask for approval and wait. The answer is true only on an explicit Approve. ``call`` is the id of the tool call
        this is about: two calls of one tool can wait at the same time."""
        loop = asyncio.get_running_loop()
        approval = PendingApproval(
            id=uuid.uuid4().hex[:10],
            thread_id=thread_id,
            tool=tool,
            input=tool_input,
            reason=reason,
            future=loop.create_future(),
            taint_only=taint_only,
        )
        self._pending[approval.id] = approval
        await emit(
            Event(
                "approval_request",
                {
                    "id": approval.id,
                    "tool": tool,
                    "input": tool_input,
                    "reason": reason,
                    "voice_approvable": voice_approvable,
                    "taint_only": taint_only,
                    "call": call,
                },
            )
        )
        try:
            answer = await asyncio.wait_for(approval.future, timeout=None if wait_forever else self._timeout_s)
        except TimeoutError:
            answer = Answer.TIMED_OUT
        except asyncio.CancelledError:  # who asked is gone; a card that stays could only be clicked into nothing
            await self._withdraw(approval, emit)
            raise
        if self._pending.pop(approval.id, None) is not None:  # otherwise it was taken back, and that has been said
            await emit(Event("approval_resolved", {"id": approval.id, "approved": bool(answer), "timed_out": answer is Answer.TIMED_OUT}))
        return answer

    async def _withdraw(self, approval: PendingApproval, emit: Callable[[Event], Awaitable[None]]) -> None:
        if self._pending.pop(approval.id, None) is None:
            return
        if not approval.future.done():
            approval.future.set_result(Answer.STOPPED)
        await emit(Event("approval_resolved", {"id": approval.id, "approved": False, "timed_out": False, "withdrawn": True}))

    async def withdraw_all(self, thread_id: str, emit: Callable[[Event], Awaitable[None]]) -> None:
        """The turn is over, whatever its cards were waiting for: take them off the dashboard."""
        for approval in list(self._pending.values()):
            if approval.thread_id == thread_id:
                await self._withdraw(approval, emit)

    def resolve(self, approval_id: str, approved: bool) -> bool:
        """Resolve a pending approval. Returns False if it is unknown or already resolved."""
        approval = self._pending.get(approval_id)
        if approval is None or approval.future.done():
            return False
        approval.future.set_result(Answer.APPROVED if approved else Answer.DECLINED)
        return True

    def release_taint(self, thread_id: str) -> int:
        """Approve the thread's pending approvals that exist only because it was tainted (Untaint click)."""
        count = 0
        for approval in list(self._pending.values()):
            if approval.thread_id == thread_id and approval.taint_only and not approval.future.done():
                approval.future.set_result(Answer.APPROVED)
                count += 1
        return count

    def deny_all(self, thread_id: str) -> int:
        """Deny every pending approval of a thread (used when its turn is stopped)."""
        count = 0
        for approval in list(self._pending.values()):
            if approval.thread_id == thread_id and not approval.future.done():
                approval.future.set_result(Answer.STOPPED)
                count += 1
        return count

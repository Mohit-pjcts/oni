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
from typing import Any

from oni.events import Event

DEFAULT_TIMEOUT_S = 30 * 60


@dataclass
class PendingApproval:
    id: str
    thread_id: str
    tool: str
    input: dict[str, Any]
    reason: str
    future: asyncio.Future[bool] = field(repr=False)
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
    ) -> bool:
        """Ask for approval and wait. Returns True only on an explicit Approve."""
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
                },
            )
        )
        timed_out = False
        try:
            approved = await asyncio.wait_for(approval.future, timeout=self._timeout_s)
        except TimeoutError:
            approved, timed_out = False, True
        finally:
            self._pending.pop(approval.id, None)
        await emit(Event("approval_resolved", {"id": approval.id, "approved": approved, "timed_out": timed_out}))
        return approved

    def resolve(self, approval_id: str, approved: bool) -> bool:
        """Resolve a pending approval. Returns False if it is unknown or already resolved."""
        approval = self._pending.get(approval_id)
        if approval is None or approval.future.done():
            return False
        approval.future.set_result(approved)
        return True

    def release_taint(self, thread_id: str) -> int:
        """Approve the thread's pending approvals that exist only because it was tainted (Untaint click)."""
        count = 0
        for approval in list(self._pending.values()):
            if approval.thread_id == thread_id and approval.taint_only and not approval.future.done():
                approval.future.set_result(True)
                count += 1
        return count

    def deny_all(self, thread_id: str) -> int:
        """Deny every pending approval of a thread (used when its turn is stopped)."""
        count = 0
        for approval in list(self._pending.values()):
            if approval.thread_id == thread_id and not approval.future.done():
                approval.future.set_result(False)
                count += 1
        return count

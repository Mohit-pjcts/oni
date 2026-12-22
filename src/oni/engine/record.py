"""What a turn did, read from its events, and how the next one is told.

A turn can end in the middle: Claude reaches its limit and Codex takes over, Mohit presses Stop, a process dies. Whoever goes
on must know which calls were made, or it makes them again and a message goes out twice. The words are written by code, so
that no model has to remember.
"""

from __future__ import annotations

import json
import re
from typing import Any

from oni.engine.base import DoneCall, Handover, TurnRequest
from oni.events import Event
from oni.policy import ONI_PREFIX
from oni.threads import ThreadStore

# oni-tools give errors back as ordinary text, plain or in the envelope their server puts around it.
_ERROR_TEXT = re.compile(r"""^\W*(?:(?:type|text|result)\W+)*(?:text\W+)?Error\b""")
OUTCOME = {"worked": "it worked", "failed": "it reported an error, and may or may not have run", "refused": "it did not run",
           "unknown": "it may or may not have run; check before you do anything like it, or tell Mohit"}


def reports_error(text: str) -> bool:
    """Does this result say that the call failed, although it came back like any other?"""
    return bool(_ERROR_TEXT.match(text[:200]))


class TurnRecord:
    """Collects one turn's calls. A researcher's are left out: what it read never leaves its quarantine."""

    def __init__(self) -> None:
        self.calls: dict[str, DoneCall] = {}
        self.cards: dict[str, DoneCall] = {}  # approval id -> the call it is about
        self.texts: list[str] = []

    def note(self, event: Event) -> None:
        data = event.data
        if data.get("agent") is not None:
            return
        if event.type == "text":
            self.texts.append(data.get("text", ""))
        elif event.type == "tool_use":
            self.calls[data["id"]] = DoneCall(data["name"], data.get("input"))
        elif event.type == "tool_result" and (call := self.calls.get(data["id"])) is not None:
            self._result(call, data)
        elif event.type == "approval_request" and (call := self._asked_about(data)) is not None:
            self.cards[data["id"]] = call
        elif (event.type == "approval_resolved" and not data.get("approved")
              and (call := self.cards.get(data["id"])) is not None and call.outcome == "unknown"):
            call.outcome, call.said = "refused", "Mohit's approval was not given"

    @staticmethod
    def _result(call: DoneCall, data: dict[str, Any]) -> None:
        said = str(data.get("preview", ""))
        if data.get("ran") is False:
            if call.outcome != "refused":
                call.outcome, call.said = "refused", said
        elif not data.get("ok") or reports_error(said):
            if call.outcome != "refused":
                call.outcome, call.said = "failed", said
        else:
            call.outcome, call.said = "worked", said

    def _asked_about(self, data: dict[str, Any]) -> DoneCall | None:
        """The call a card belongs to: by its id, or else the one with the same tool and arguments."""
        if (call := self.calls.get(data.get("call") or "")) is not None:
            return call
        waiting = [c for c in self.calls.values() if c.name == data.get("tool") and c.outcome == "unknown"]
        return next((c for c in waiting if c.input == data.get("input")), waiting[-1] if len(waiting) == 1 else None)

    def handover(self, before: Handover | None = None) -> Handover:
        """Everything done for the message, with what an engine before this one did."""
        first = before or Handover()
        return Handover([*first.calls, *self.calls.values()], "\n\n".join(t for t in (first.text, *self.texts) if t))


def calls_text(calls: list[DoneCall]) -> str:
    lines = []
    for n, call in enumerate(calls, 1):
        shown = json.dumps(call.input, ensure_ascii=False, default=str)[:1500]
        said = (f": {call.said}" if call.outcome == "refused" else f". Result: {call.said}") if call.said else ""
        lines.append(f"{n}. {call.name.removeprefix(ONI_PREFIX)} {shown}\n   {OUTCOME[call.outcome]}{said}")
    return "\n".join(lines)


def handover_text(handover: Handover) -> str:
    """What Codex must know about the turn it takes over in the middle."""
    parts = ["Claude started on this message and had to stop before it was finished. Go on from there."]
    if handover.calls:
        parts.append("These calls were already made for this message. Do not make them again:\n" + calls_text(handover.calls))
    if handover.text:
        parts.append(f"Mohit has already seen this part of the answer:\n{handover.text[-4000:]}")
    return "\n\n".join(parts)


def close_books(threads: ThreadStore, request: TurnRequest, record: TurnRecord, ended: str | None, stopped: bool) -> None:
    """A turn is over: if it gave no answer, tell the session's next turn, on either engine, what it did. ``ended`` is ""
    after an answer, otherwise how it ended, and None when it was cut off in the middle."""
    if ended is None and stopped:
        ended = "Mohit stopped it"
    if ended == "" or (thread := threads.get(request.thread_id)) is None:
        return
    did = record.handover(request.handover)
    note = ""  # cut off because the server goes down: its next start tells about that turn
    if ended and (did.calls or did.text or thread.session_id):  # otherwise the transcript says it all
        note = f"Mohit: {request.prompt[:2000]}\n\nOni: (no answer: {ended}. "
        note += (f"Before that these calls were made for it, so do not make them again without asking:\n{calls_text(did.calls)}\n)"
                 if did.calls else "No tool was called for it.)")
        if did.text:
            note += f"\nMohit had seen this much of the answer:\n{did.text[-2000:]}"
    # An engine that answered by a session of its own has what was carried; this one may never have passed it on.
    if text := "\n\n".join(t for t in (request.carry, note) if t):
        request.note = text
        threads.add_carryover(thread.id, text)

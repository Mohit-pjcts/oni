"""The event stream between an engine and its clients (dashboard, iPhone, CLI).

An :class:`Event` is a small JSON-serialisable record. Engines translate their native
messages into these so clients never depend on the Claude SDK's types.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

EventType = Literal[
    "prompt",  # {text}   what started the turn; only written to the trace, never emitted
    "submitted",  # Stream receipt, including message_id and routed Space
    "turn_started",  # {thread_id, engine}
    "text",  # {text}                  assistant text block (final text of a step)
    "text_delta",  # {text, agent: None}   the next characters of the block being written; its "text" event replaces them
    "doing",  # {what: thinking|tool, tool}   what the main agent has just started on, before there is anything to show
    "thinking",  # {text}
    "tool_use",  # {id, name, input, agent}
    "tool_result",  # {id, ok, preview, ran}   ran is False when the gate or a wrong argument kept the call from starting
    "approval_request",  # {id, tool, input, reason, voice_approvable, taint_only, call}   call: the tool_use it is about
    # {id, approved, timed_out, withdrawn}   timed_out: nobody answered, as opposed to Mohit declining; withdrawn: the turn
    # that asked is over
    "approval_resolved",
    "taint",  # {tool, reason}           the turn just became tainted
    "usage",  # {five_hour, seven_day, status, resets_at}
    # {text, session_id, is_error, cost_usd, turns, tokens}   cost_usd and tokens["models"]: the engine session's totals so far,
    "result",  # not the turn's; TraceStore and TokenLog work out the turn's share
    "error",  # {message, kind}   login | engine | rate_limit | billing | cancelled | client
    "phone_action",  # {type: open_app|open_url|run_shortcut, name|url}  for the calling Shortcut to execute
    "vault_touch",  # {kind: search|read|write, paths: [relative paths], agent}   which notes a tool just touched
    "engine_switch",  # {from, to, reason, resets_at}   failover: the next events come from another engine
]

# Shown while they happen and kept nowhere: not in the trace, not in a run's replay buffer. What they announce arrives as
# a stored event of its own.
LIVE_ONLY = frozenset({"text_delta", "doing"})
# What a watcher must not miss, however far behind it is: the cards, and how a turn ended.
MUST_ARRIVE = frozenset({"approval_request", "approval_resolved", "result", "error"})


@dataclass
class Event:
    """One event in a turn's stream."""

    type: EventType
    data: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_json(self) -> str:
        return json.dumps(asdict(self), default=str)

    @classmethod
    def from_json(cls, raw: str) -> Event:
        d = json.loads(raw)
        return cls(type=d["type"], data=d.get("data", {}), ts=d.get("ts", time.time()))


@dataclass
class Acts:
    """What a turn did, by tool name: what it called, and what the approval gate held back (which therefore never ran)."""

    ran: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)  # nobody answered in time
    declined: list[str] = field(default_factory=list)  # Mohit said no


def acts(events: Iterable[tuple[str, dict[str, Any]]]) -> Acts:
    """Read a turn's ``(type, data)`` events. A refusal does not count if the same call was approved on another try, and a
    decline does not count if Mohit approved another version of it (he wanted the text worded differently)."""
    out, asked, answers = Acts(), {}, {}
    for type_, data in events:
        if type_ == "tool_use":
            out.ran.append(str(data.get("name", "")))
        elif type_ == "approval_request":
            asked[data.get("id")] = (str(data.get("tool", "")), data.get("input"))
        elif type_ == "approval_resolved":
            answers[data.get("id")] = data
    granted = [call for key, call in asked.items() if answers.get(key, {}).get("approved")]
    for key, call in asked.items():
        answer = answers.get(key)
        if answer and answer.get("approved"):
            continue
        if call[0] in out.ran:
            out.ran.remove(call[0])
        if answer is None or answer.get("withdrawn") or call in granted:  # still waiting for a click when the turn was cut off
            continue
        if answer.get("timed_out"):
            out.unanswered.append(call[0])
        elif not any(tool == call[0] for tool, _ in granted):
            out.declined.append(call[0])
    return out


def tool_names(names: list[str]) -> str:
    """``search_vault, send_imessage (2 times)``: each tool once, in first-use order."""
    short = [n.removeprefix("mcp__oni__") for n in names]
    return ", ".join(n if (c := short.count(n)) == 1 else f"{n} ({c} times)" for n in dict.fromkeys(short))


def already_called(names: list[str]) -> str:
    """The end of a sentence about a turn that did not finish: what may have happened all the same."""
    return f" (it had already called: {tool_names(names)})" if names else ""


def not_approved(names: list[str]) -> str:
    return f"{tool_names(names)} needed your approval and nobody answered in time"

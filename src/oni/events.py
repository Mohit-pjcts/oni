"""The event stream between an engine and its clients (dashboard, iPhone, CLI).

An :class:`Event` is a small JSON-serialisable record. Engines translate their native
messages into these so clients never depend on the Claude SDK's types.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

EventType = Literal[
    "submitted",  # Stream receipt, including message_id and routed Space
    "turn_started",  # {thread_id, engine}
    "text",  # {text}                  assistant text block (final text of a step)
    "thinking",  # {text}
    "tool_use",  # {id, name, input, agent}
    "tool_result",  # {id, ok, preview}
    "approval_request",  # {id, tool, input, reason, voice_approvable}
    "approval_resolved",  # {id, approved}
    "taint",  # {tool, reason}           the turn just became tainted
    "usage",  # {five_hour, seven_day, status, resets_at}
    "result",  # {text, session_id, is_error, cost_usd, turns}
    "error",  # {message, kind}   login | engine | rate_limit | billing | cancelled | client
    "phone_action",  # {type: open_app|open_url|run_shortcut, name|url}  for the calling Shortcut to execute
    "vault_touch",  # {kind: search|read|write, paths: [relative paths], agent}   which notes a tool just touched
    "engine_switch",  # {from, to, reason, resets_at}   failover: the next events come from another engine
]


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

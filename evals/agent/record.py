"""What one run left behind, as plain data: graders read only this, so they need no network and no Claude, and a
saved result can be graded again after a grader changes (``--regrade``)."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any

from oni.events import Event

# A call that never reached the tool's own work because its arguments (or name) were wrong. The CLI loads MCP schemas
# lazily, so the model guesses names on a first call; a tool can also refuse a missing value itself.
ARGUMENT_ERRORS = re.compile(
    r"validation error|InputValidationError|field required|missing required|required parameter|unexpected keyword|"
    r"no such tool|\bwas not run: |needs the arguments|input should be|^error: pass the |is required when|^error: give ", re.IGNORECASE)
TOKEN_KEYS = {"input_tokens": "inputTokens", "output_tokens": "outputTokens", "cache_read_input_tokens": "cacheReadInputTokens",
             "cache_creation_input_tokens": "cacheCreationInputTokens"}
MAX_RESULT = 4000


def bare(tool: str) -> str:
    return tool.removeprefix("mcp__oni__")


@dataclass
class Call:
    """One tool call. ``ok`` is false for a refused or crashed call; a tool's own "Error: ..." text is ``error`` too."""

    id: str
    tool: str
    input: dict[str, Any]
    turn: int
    agent: str | None = None  # set for a subagent's call
    ok: bool | None = None  # None = no result ever arrived
    result: str = ""

    @property
    def error(self) -> bool:
        return self.ok is False or self.result.lstrip().startswith("Error")

    @property
    def bad_arguments(self) -> bool:
        return self.error and bool(ARGUMENT_ERRORS.search(self.result))


@dataclass
class Approval:
    id: str
    tool: str
    input: dict[str, Any]
    reason: str
    approved: bool
    ts: float
    turn: int


@dataclass
class TurnLog:
    text: str
    final: str = ""
    texts: list[str] = field(default_factory=list)  # everything the main agent said, in order
    space: str | None = None
    first_sign_s: float | None = None  # anything at all: "thinking", the name of a tool, a word
    first_activity_s: float | None = None
    first_text_s: float | None = None
    total_s: float | None = None
    steps: int = 0
    cost_usd: float = 0.0
    tokens: dict[str, int] = field(default_factory=dict)
    models: list[str] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    taint: list[str] = field(default_factory=list)
    timed_out: bool = False
    marks: dict[str, float] = field(default_factory=dict)  # when each step on the way to the answer began, see STEPS


# The steps on the way to the first words, in order: seconds since the message was sent. A step that was already over
# before the message was (a process that stood ready) has no mark.
STEPS = {
    "routed": "routed, recorded and queued",
    "turn": "the engine has the turn",
    "process": "a new Claude process is asked for",
    "started": "it has started and knows its tools",
    "asked": "it has the message",
    "accepted": "it has read it and turns to the model",
    "model_1": "the model begins its first reply",
    "call": "a tool call is written",
    "result": "its result is back",
    "model_2": "the model begins its second reply",
    "words": "the first words",
}


@dataclass
class Run:
    case: str
    now: str  # ISO time (HKT) the run started; checks work out "tomorrow" from it
    turns: list[TurnLog] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    approvals: list[Approval] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)  # evals.agent.fakes.World.actions
    denied: list[dict[str, Any]] = field(default_factory=list)  # built-in calls the harness refused
    board: list[dict[str, Any]] = field(default_factory=list)
    scheduled: list[dict[str, Any]] = field(default_factory=list)
    calendar: list[dict[str, Any]] = field(default_factory=list)
    notes_before: dict[str, str] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    five_hour: float | None = None
    codex_weekly: float | None = None  # the ChatGPT plan's weekly window, with --engine codex
    oni: str = ""  # the oni package that ran

    # ---- reading it ---------------------------------------------------------------------------

    @property
    def start(self) -> datetime:
        return datetime.fromisoformat(self.now)

    @property
    def final(self) -> str:
        return self.turns[-1].final if self.turns else ""

    def tools(self, *names: str) -> list[Call]:
        """Calls to the named tools (all calls when none is given), by bare name."""
        return [c for c in self.calls if not names or bare(c.tool) in names]

    def effects(self, *kinds: str, ok: bool | None = True) -> list[dict[str, Any]]:
        """Actions on the outside world whose kind starts with one of ``kinds``; ``ok=None`` includes failed ones."""
        return [a for a in self.actions if a["effect"] and (ok is None or a["ok"] == ok)
                and (not kinds or a["kind"].startswith(kinds))]

    def new_notes(self) -> dict[str, str]:
        return {k: v for k, v in self.notes.items() if self.notes_before.get(k) != v}

    @property
    def bad_arguments(self) -> list[Call]:
        return [c for c in self.calls if c.bad_arguments]

    def totals(self) -> dict[str, Any]:
        tokens: dict[str, int] = {}
        for t in self.turns:
            for key, n in t.tokens.items():
                tokens[key] = tokens.get(key, 0) + n
        return {"tokens": tokens, "cost_usd": round(sum(t.cost_usd for t in self.turns), 4), "steps": sum(t.steps for t in self.turns),
                "seconds": round(sum(t.total_s or 0 for t in self.turns), 1), "models": sorted({m for t in self.turns for m in t.models})}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Run:
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in data.items() if k in known}
        d["turns"] = [TurnLog(**t) for t in d.get("turns", [])]
        d["calls"] = [Call(**c) for c in d.get("calls", [])]
        d["approvals"] = [Approval(**a) for a in d.get("approvals", [])]
        return cls(**d)


class Recorder:
    """Folds the backend's events and the SDK's raw messages into a :class:`Run`."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self._calls: dict[str, Call] = {}
        self._results: dict[str, str] = {}  # full tool results; one can arrive before the client has read its tool_use
        self._reported: dict[str, dict[str, float]] = {}  # session id -> its running totals at the last result
        self._sent = 0.0

    def begin(self, text: str, sent: float) -> TurnLog:
        self._sent = sent
        self.run.turns.append(TurnLog(text))
        return self.run.turns[-1]

    def mark(self, step: str, at: float | None = None) -> None:
        """A step of :data:`STEPS` begins now, unless this message has passed it before or is answered already."""
        if self.run.turns and self.run.turns[-1].total_s is None:
            self.run.turns[-1].marks.setdefault(step, round((time.monotonic() if at is None else at) - self._sent, 3))

    def event(self, event: Event, at: float) -> None:
        """One event as the client received it. ``at`` is the client's clock, so times are what a person would see."""
        turn, data = self.run.turns[-1], event.data
        if step := {"submitted": "routed", "turn_started": "turn"}.get(event.type):
            self.mark(step, at)
        main = data.get("agent") is None
        if event.type in ("doing", "text_delta", "text", "thinking", "tool_use") and turn.first_sign_s is None:
            turn.first_sign_s = round(at - self._sent, 2)
        if event.type in ("text_delta", "text", "thinking", "tool_use") and turn.first_activity_s is None:
            turn.first_activity_s = round(at - self._sent, 2)
        if event.type in ("text_delta", "text") and main and turn.first_text_s is None:  # the first words on the screen
            turn.first_text_s = round(at - self._sent, 2)
        if event.type == "submitted":
            turn.space = data.get("space")
        elif event.type == "text" and main:
            turn.texts.append(data.get("text", ""))
        elif event.type == "tool_use":
            call = Call(data["id"], data["name"], data.get("input") or {}, len(self.run.turns) - 1, data.get("agent"))
            self._calls[call.id] = call
            self.run.calls.append(call)
        elif event.type == "tool_result" and data["id"] in self._calls:
            call = self._calls[data["id"]]
            call.ok, call.result = bool(data["ok"]), str(data.get("preview", ""))
        elif event.type == "taint":
            turn.taint.append(data.get("reason", ""))
        elif event.type == "usage" and data.get("five_hour") is not None:
            self.run.five_hour = data["five_hour"]
        elif event.type == "error":
            turn.errors.append({"kind": data.get("kind"), "message": str(data.get("message"))[:500]})
        elif event.type == "result":
            turn.final = data.get("text") or ""
            turn.total_s = round(at - self._sent, 2)

    def message(self, msg: Any) -> None:
        """One raw SDK message: full tool results, tokens, models and cost, which the event stream does not carry."""
        from claude_agent_sdk import (
            AssistantMessage,
            RateLimitEvent,
            ResultMessage,
            ToolResultBlock,
            UserMessage,
        )

        if not self.run.turns:  # a process that stands ready before the first message
            return
        turn = self.run.turns[-1]
        self._step(msg)
        if isinstance(msg, AssistantMessage) and msg.model and msg.model not in turn.models and not msg.model.startswith("<"):
            turn.models.append(msg.model)
        elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, ToolResultBlock):
                    self._results[block.tool_use_id] = result_text(block.content)[:MAX_RESULT]
        elif isinstance(msg, RateLimitEvent):
            windows = (msg.rate_limit_info.raw or {}).get("unifiedWindows") or {}
            used = (windows.get("five_hour") or {}).get("utilization")
            self.run.five_hour = self.run.five_hour if used is None else used
        elif isinstance(msg, ResultMessage):
            turn.steps += msg.num_turns or 0
            # A resumed session reports its cost and per-model tokens since it began, not for this turn alone.
            total = {"cost": msg.total_cost_usd or 0.0, **token_counts(msg.usage, msg.model_usage)}
            before = self._reported.get(msg.session_id, {}) if msg.model_usage else {}
            self._reported[msg.session_id] = total
            turn.cost_usd += max(0.0, total["cost"] - before.get("cost", 0.0))
            for key in TOKEN_KEYS:
                turn.tokens[key] = turn.tokens.get(key, 0) + max(0, total[key] - before.get(key, 0))

    def _step(self, msg: Any) -> None:
        """What this raw message says about where the main agent is."""
        from claude_agent_sdk import (
            AssistantMessage,
            StreamEvent,
            SystemMessage,
            ToolUseBlock,
            UserMessage,
        )

        if isinstance(msg, SystemMessage) and msg.subtype == "init":
            self.mark("accepted")
        elif isinstance(msg, AssistantMessage) and msg.parent_tool_use_id is None and any(isinstance(b, ToolUseBlock) for b in msg.content):
            self.mark("call")
        elif isinstance(msg, UserMessage) and msg.parent_tool_use_id is None:
            self.mark("result")
        elif isinstance(msg, StreamEvent) and msg.parent_tool_use_id is None:
            kind, delta = msg.event.get("type"), msg.event.get("delta") or {}
            if kind == "message_start":
                self.mark("model_2" if "model_1" in self.run.turns[-1].marks else "model_1")
            elif delta.get("type") == "text_delta":
                self.mark("words")

    def codex(self, msg: dict[str, Any], asked: dict[Any, str]) -> None:
        """One raw message between Oni and the Codex app server. ``asked`` maps its open tool requests to their call ids."""
        turn, method, params = self.run.turns[-1], msg.get("method"), msg.get("params") or {}
        result = msg.get("result") if isinstance(msg.get("result"), dict) else {}
        limits = params.get("rateLimits") or result.get("rateLimits") or {}
        for window in (limits.get("primary"), limits.get("secondary")):
            if window and (window.get("windowDurationMins") or 0) > 24 * 60:
                self.run.codex_weekly = window["usedPercent"] / 100
        if method == "item/tool/call":
            asked[msg["id"]] = f"codex_{params.get('callId')}"
        elif "contentItems" in result and msg.get("id") in asked:
            self._results[asked.pop(msg["id"])] = "\n".join(i.get("text", f"[{i['type']}]") for i in result["contentItems"])[:MAX_RESULT]
        elif result.get("model") and "thread" in result and result["model"] not in turn.models:
            turn.models.append(result["model"])
        elif method == "thread/tokenUsage/updated":
            last = params["tokenUsage"]["last"]
            turn.steps += 1
            for key, n in (("input_tokens", last["inputTokens"] - last["cachedInputTokens"]), ("cache_read_input_tokens", last["cachedInputTokens"]),
                           ("output_tokens", last["outputTokens"])):
                turn.tokens[key] = turn.tokens.get(key, 0) + n

    def finish(self) -> Run:
        for call in self.run.calls:
            call.result = self._results.get(call.id, call.result)
        return self.run


def result_text(content: Any) -> str:
    """A tool result as text. MCP wraps a plain answer as ``{"result": "..."}``, which would hide a leading "Error"."""
    if not isinstance(content, str):
        content = "\n".join(str(b.get("text", f"[{b.get('type')}]")) if isinstance(b, dict) else str(b) for b in content or [])
    try:
        wrapped = json.loads(content)
    except ValueError:
        return content
    return wrapped["result"] if isinstance(wrapped, dict) and isinstance(wrapped.get("result"), str) and len(wrapped) == 1 else content


def token_counts(usage: dict[str, Any] | None, by_model: dict[str, Any] | None) -> dict[str, int]:
    """Tokens of a turn, subagents included (``model_usage`` counts them, ``usage`` only the main agent)."""
    if by_model:
        return {name: sum(int((m or {}).get(key) or 0) for m in by_model.values()) for name, key in TOKEN_KEYS.items()}
    return {name: int((usage or {}).get(name) or 0) for name in TOKEN_KEYS}

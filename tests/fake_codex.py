"""A scripted ``codex app-server``: it speaks the real protocol over a pretend pipe, so no test starts Codex or a model.

A script is an async function that gets the :class:`Session` and plays the model: it says things, calls tools, or breaks."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Self

from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from oni.approvals import ApprovalBroker
from oni.engine.base import TurnRequest
from oni.engine.builtins import Output
from oni.engine.claude import ClaudeEngine
from oni.engine.codex import CodexEngine
from oni.engine.failover import FailoverEngine
from oni.engine.toolbox import OniTool
from oni.events import Event
from oni.threads import ThreadStore
from oni.usage import UsageTracker

from .fakes import factory, result

PLAN = {"type": "chatgpt", "planType": "plus"}


def limits(five_hour: int = 10, weekly: int = 20, **more: Any) -> dict[str, Any]:
    now = int(time.time())
    return {"primary": {"usedPercent": five_hour, "windowDurationMins": 300, "resetsAt": now + 3600},
            "secondary": {"usedPercent": weekly, "windowDurationMins": 10080, "resetsAt": now + 86400}, "planType": "plus", **more}


class Session:
    """One app server process, from the script's side."""

    def __init__(self, server: FakeCodex, args: tuple[str, ...], cwd: Path) -> None:
        self.server, self.args, self.cwd = server, args, cwd
        self.thread: dict[str, Any] = {}  # the thread/start parameters
        self.turn: dict[str, Any] = {}  # the turn/start parameters
        self.closed = False
        self.replies: dict[Any, asyncio.Future[dict[str, Any]]] = {}
        self._out: asyncio.Queue[str | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._n = 0

    # ---- what a script can do -----------------------------------------------------------------------------------

    @property
    def prompt(self) -> str:
        return self.turn["input"][0]["text"]

    def raw(self, line: str) -> None:
        self._out.put_nowait(line)

    def note(self, method: str, **params: Any) -> None:
        self.raw(json.dumps({"method": method, "params": params}))

    def item(self, kind: str, method: str = "item/completed", **fields: Any) -> None:
        self._n += 1
        self.note(method, item={"type": kind, "id": f"i{self._n}", **fields})

    def say(self, text: str) -> None:
        for piece in (text[: len(text) // 2], text[len(text) // 2:]):
            self.note("item/agentMessage/delta", delta=piece)
        self.item("agentMessage", text=text)

    async def ask(self, method: str, **params: Any) -> dict[str, Any]:
        """A request from Codex to Oni; the whole reply message."""
        self._n += 1
        key = f"req{self._n}"
        self.replies[key] = asyncio.get_running_loop().create_future()
        self.raw(json.dumps({"id": key, "method": method, "params": params}))
        return await self.replies[key]

    async def call(self, tool: str, args: Any = None, **more: Any) -> str:
        """Call a tool like the model does, and return the text the model gets."""
        self._n += 1
        reply = await self.ask("item/tool/call", **({"callId": f"c{self._n}", "tool": tool, "arguments": args or {}} | more))
        self.last = reply["result"]
        return "\n".join(i.get("text", f"[{i['type']}]") for i in reply["result"]["contentItems"])

    def fail(self, info: Any, message: str = "it broke") -> None:
        self.note("turn/completed", turn={"status": "failed", "error": {"message": message, "codexErrorInfo": info}})

    def die(self) -> None:
        self._out.put_nowait(None)

    # ---- the transport Oni holds --------------------------------------------------------------------------------

    async def send(self, line: str) -> None:
        if self.closed:
            raise BrokenPipeError
        message = json.loads(line)
        method, key, params = message.get("method"), message.get("id"), message.get("params")
        if method is None:
            self.replies[key].set_result(message)
            return
        if key is None:
            return
        if method in self.server.refuse:
            self.raw(json.dumps({"id": key, "error": {"code": 1, "message": "no"}}))
            return
        if method == "thread/start":
            self.thread = params
        elif method == "turn/start":
            self.turn = params
            script = self.server.researcher if any("model_catalog_json" in a for a in self.args) else self.server.script
            self._task = asyncio.create_task(self._play(script))
        results: dict[str, Any] = {
            "account/read": {"account": self.server.account},
            "account/rateLimits/read": {"rateLimits": self.server.limits, "ordinaryUsageAllowed": self.server.allowed},
            "config/read": {"config": {"mcp_servers": {"notes.app": {"enabled": True}, "browser": {}}, **self.server.config}},
            "thread/start": {"thread": {"id": "t1"}, "modelProvider": self.server.provider, "model": "gpt-test"},
        }
        self.raw(json.dumps({"id": key, "result": results.get(method, {})}))

    async def _play(self, script: Script) -> None:
        await script(self)
        self.note("turn/completed", turn={"status": "completed"})

    async def lines(self) -> AsyncIterator[str]:
        while (line := await self._out.get()) is not None:
            yield line

    async def close(self) -> None:
        self.closed = True
        if self._task:
            self._task.cancel()


Script = Callable[[Session], Awaitable[None]]


async def hello(s: Session) -> None:
    s.say("hello")


class FakeCodex:
    """Stands for the installed Codex: every process Oni starts is a :class:`Session` in ``sessions``."""

    def __init__(self, script: Script = hello, researcher: Script = hello) -> None:
        self.script, self.researcher = script, researcher
        self.account: dict[str, Any] | None = PLAN
        self.limits, self.allowed, self.provider = limits(), True, "openai"
        self.refuse: set[str] = set()
        self.config: dict[str, Any] = {}  # more of Mohit's config file
        self.sessions: list[Session] = []

    async def launch(self, args: Any, cwd: Path) -> Session:
        self.sessions.append(Session(self, tuple(args), cwd))
        return self.sessions[-1]


def tool(name: str, *required: str, **optional: str) -> OniTool:
    kinds = dict.fromkeys(required, "string") | optional
    return OniTool(name, f"{name} does what its name says.",
                   {"type": "object", "properties": {k: {"type": v} for k, v in kinds.items()}, "required": list(required)})


class FakeTools:
    """oni-tools: records what really ran."""

    def __init__(self, *tools: OniTool, results: dict[str, Any] | None = None, down: bool = False) -> None:
        self.tools, self.results, self.down = list(tools), results or {}, down
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.space: str | None = None

    async def __aenter__(self) -> Self:
        if self.down:
            raise ConnectionError("oni-tools is not reachable")
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def call(self, name: str, args: dict[str, Any]) -> Output:
        self.calls.append((name, args))
        result = self.results.get(name, f"{name} ok")
        if isinstance(result, Exception):
            raise result
        return result if isinstance(result, Output) else Output(result)


MODELS = [{"slug": "gpt-test", "visibility": "list", "shell_type": "shell_command", "apply_patch_tool_type": "freeform", "tool_mode": "code"}]


class Rig:
    """A Codex engine with everything around it faked."""

    def __init__(self, script: Script = hello, *tools: OniTool, researcher: Script = hello, results: dict[str, Any] | None = None,
                 approvals: ApprovalBroker | None = None, threads: ThreadStore | None = None, usage: UsageTracker | None = None,
                 models: list[dict[str, Any]] | None = None, down: bool = False) -> None:
        self.codex, self.tools = FakeCodex(script, researcher), FakeTools(*tools, results=results, down=down)
        self.threads, self.approvals, self.usage = threads or ThreadStore(), approvals or ApprovalBroker(), usage or UsageTracker()

        def server(url: str, space: str | None) -> FakeTools:
            self.tools.space = space
            return self.tools

        async def catalogue() -> list[dict[str, Any]]:
            return MODELS if models is None else models

        self.engine = CodexEngine(self.threads, self.approvals, self.usage, launch=self.codex.launch, tools=server, models=catalogue)


async def turn(rig: Rig, prompt: str = "do it", answers: tuple[bool, ...] = (), taint: str | None = None, **request: Any) -> list[Event]:
    """Run one turn. ``answers`` are Mohit's clicks, in order; a card beyond them is an error."""
    thread = rig.threads.create("t")
    if taint:
        rig.threads.add_taint(thread.id, taint)
    events, clicks = [], list(answers)
    async for e in rig.engine.run_turn(TurnRequest(thread.id, prompt, **request)):
        events.append(e)
        if e.type == "approval_request":
            assert rig.approvals.resolve(e.data["id"], clicks.pop(0))
    rig.thread = rig.threads.get(thread.id)
    return events


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [e.data for e in events if e.type == kind]


def pair(claude_script, codex_script=hello, *tools, **kw):
    """The failover engine over the real Claude and Codex engines."""
    codex = Rig(codex_script, *tools, **kw)
    claude = ClaudeEngine(codex.threads, codex.approvals, codex.usage, client_factory=factory(claude_script))
    return FailoverEngine(claude, codex.engine, codex.usage), codex


async def run(engine, codex, clicks=(), **request):
    events, clicks = [], list(clicks)
    async for e in engine.run_turn(TurnRequest(codex.threads.create("t").id, "text Sam I'm late and look up the ferry", **request)):
        events.append(e)
        if e.type == "approval_request":
            codex.approvals.resolve(e.data["id"], clicks.pop(0))
    return events


def limit_after(*calls, kind="rate_limit"):
    """Claude makes these calls (name, input, result or None if it died first), then hits its limit."""
    async def script(options, client):
        for n, (name, data, said) in enumerate(calls):
            yield AssistantMessage(content=[ToolUseBlock(id=f"u{n}", name=name, input=data)], model="m")
            answer = await options.can_use_tool(name, data, ToolPermissionContext(tool_use_id=f"u{n}"))
            if not isinstance(answer, PermissionResultAllow):
                yield UserMessage(content=[ToolResultBlock(tool_use_id=f"u{n}", content=answer.message, is_error=True)])
            elif said is not None:
                yield UserMessage(content=[ToolResultBlock(tool_use_id=f"u{n}", content=said)])
        yield AssistantMessage(content=[TextBlock(text="limit")], model="m",
                               error="rate_limit" if kind == "rate_limit" else "authentication_failed")
        yield result(text="limit", is_error=True)
    return script

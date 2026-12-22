"""Stop holds at every moment of a turn, on either engine and between them: after it, nothing more happens for that message."""

from __future__ import annotations

import asyncio
import os
import sys
import time

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    TextBlock,
    ToolPermissionContext,
)

from oni.approvals import ApprovalBroker
from oni.engine import app_server
from oni.engine import claude as claude_engine
from oni.engine.base import TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.engine.codex import CodexEngine
from oni.engine.failover import FailoverEngine
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker

from .fake_codex import Rig, tool
from .fakes import FakeClient, factory, result
from .test_builtins import alive
from .test_failover import pair

ADD = "mcp__oni__add_board_task"


async def limit(options, client):
    yield AssistantMessage(content=[TextBlock(text="limit")], model="m", error="rate_limit")
    yield result(text="limit", is_error=True)


async def searches(s) -> None:
    s.answer = await s.call("search_vault", {"query": "x"})
    s.say("I did it")


async def stopped_at(engine, threads, moment: str, wait: float = 0.0):
    """Run a turn through the manager and press Stop at the first event of this type."""
    manager, thread, seen, said = TurnManager(engine), threads.create("t").id, [], None
    run = manager.start(TurnRequest(thread, "x"))
    async with asyncio.timeout(5):
        async for event in run.stream():
            seen.append(event.type)
            if event.type == moment and said is None:
                if wait:  # without: a click in the very moment, before the engine's own task has taken its first step
                    await asyncio.sleep(wait)
                said = await manager.stop(thread)
        await asyncio.gather(run.task)
    assert not manager.is_running(thread)
    return said, seen, run


@pytest.mark.parametrize("blocked", [True, False])
@pytest.mark.parametrize("moment", ["engine_switch", "turn_started"])
async def test_stop_between_the_engines_is_binding(moment, blocked) -> None:
    engine, codex = pair(limit, searches, tool("search_vault", "query"))
    if blocked:
        codex.usage.update({"status": "rejected", "resetsAt": int(time.time()) + 3600})
    said, seen, run = await stopped_at(engine, codex.threads, moment)
    assert said and run.outcome() == ("stopped", "stopped") and "result" not in seen and seen[-1] == "error"
    assert codex.tools.calls == [] and all(s.closed for s in codex.codex.sessions)


@pytest.mark.parametrize("failover", [False, True])
async def test_stop_while_claude_starts(failover) -> None:
    ran = []

    async def script(options, client):
        ran.append(await options.can_use_tool(ADD, {"title": "x"}, ToolPermissionContext(tool_use_id="a")))
        yield result(text="done")

    class Slow(FakeClient):
        async def __aenter__(self):
            await asyncio.sleep(0.2)
            return self

    rig = Rig()
    engine = ClaudeEngine(rig.threads, rig.approvals, rig.usage, client_factory=lambda options: Slow(script, options))
    said, seen, run = await stopped_at(FailoverEngine(engine, rig.engine, rig.usage) if failover else engine, rig.threads, "turn_started", 0.05)
    assert said and run.outcome()[0] == "stopped" and seen == ["turn_started", "error"] and ran == []
    assert rig.codex.sessions == []


async def test_stop_before_the_engine_has_begun() -> None:
    rig = Rig(searches, tool("search_vault", "query"))
    manager, thread = TurnManager(rig.engine), rig.threads.create("t").id
    run = manager.start(TurnRequest(thread, "x"))
    assert await manager.stop(thread)
    await run.task
    assert run.outcome()[0] == "stopped" and rig.codex.sessions == [] and [e.type for e in run.events] == ["error"]


async def test_a_claude_that_ignores_the_interrupt_is_ended_and_may_do_nothing_meanwhile(monkeypatch) -> None:
    monkeypatch.setattr(claude_engine, "STOP_S", 0.1)
    verdicts = []

    async def deaf(options, client):
        yield AssistantMessage(content=[TextBlock(text="working")], model="m")
        while not client.interrupted:
            await asyncio.sleep(0.01)
        hook = options.hooks["PreToolUse"][0].hooks[0]
        verdicts.append(await options.can_use_tool(ADD, {"title": "x"}, ToolPermissionContext(tool_use_id="a")))
        verdicts.append(await hook({"tool_name": "Read", "tool_input": {"file_path": "/x"}}, "b", None))  # one the CLI allows by itself
        await asyncio.sleep(60)
        yield result()

    threads = ThreadStore()
    engine = ClaudeEngine(threads, ApprovalBroker(), UsageTracker(), client_factory=factory(deaf))
    said, seen, _ = await stopped_at(engine, threads, "text")
    assert said and seen[-1] == "error" and FakeClient.last.closed
    assert not isinstance(verdicts[0], PermissionResultAllow) and verdicts[1]["hookSpecificOutput"]["permissionDecision"] == "deny"


async def test_a_yes_that_comes_with_the_stop_does_not_count() -> None:
    """Mohit clicks Approve and Stop in the same moment: the card is answered, and the call must still not run."""
    async def sends(s) -> None:
        s.answer = await s.call("send_imessage", {"recipient": "+85200000000", "message": "hi"})

    rig = Rig(sends, tool("send_imessage", "recipient", "message"))
    async for event in rig.engine.run_turn(TurnRequest(rig.threads.create("t").id, "x")):
        if event.type == "approval_request":
            rig.approvals.resolve(event.data["id"], True)
            await rig.engine.stop(rig.threads.list()[0].id)
    assert rig.tools.calls == [] and event.data["kind"] == "cancelled"


async def test_stop_after_the_answer_changes_nothing() -> None:
    rig = Rig()
    thread = rig.threads.create("t").id
    async for event in rig.engine.run_turn(TurnRequest(thread, "x")):
        if event.type == "result":
            assert await rig.engine.stop(thread) is False
    assert [m.role for m in rig.threads.messages(thread)] == ["user", "assistant"] and not rig.threads.get(thread).carryover


FAKE = '''#!{python}
import json, os, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
open("{folder}/pid", "w").write(str(os.getpid()))
def out(m): print(json.dumps(m), flush=True)
for line in sys.stdin:
    m = json.loads(line); key, method = m.get("id"), m.get("method")
    if key is None or method is None: continue
    out({{"id": key, "result": {{"account/read": {{"account": {{"type": "chatgpt"}}}},
                                "thread/start": {{"thread": {{"id": "t"}}, "modelProvider": "openai"}}}}.get(method, {{}})}})
    if method == "turn/start":
        out({{"id": "r1", "method": "item/tool/call", "params": {{"callId": "c", "tool": "Bash", "arguments": {{"command": "sleep 71.25"}}}}}})
time.sleep(600)
'''


@pytest.mark.parametrize("gap", [None, 0.0, 0.01, 0.05])
async def test_stop_and_then_the_server_going_down_leaves_no_process(tmp_path, monkeypatch, gap) -> None:
    """The second cancel arrives while the first one is still cleaning up. This Codex ignores being asked to leave."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "codex").write_text(FAKE.format(python=sys.executable, folder=tmp_path))
    (folder / "codex").chmod(0o755)
    monkeypatch.setattr(app_server, "EXIT_S", 0.3)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    threads = ThreadStore()
    engine = CodexEngine(threads, ApprovalBroker(), UsageTracker(), tools=lambda url, space: Rig().tools)
    manager, thread = TurnManager(engine), threads.create("t").id
    run = manager.start(TurnRequest(thread, "x"))
    async for event in run.stream():
        if event.type == "tool_use":
            break
    await asyncio.sleep(0.2)
    pid = int((tmp_path / "pid").read_text())
    if gap is not None:
        assert await manager.stop(thread)
        await asyncio.sleep(gap)
    await manager.shutdown()
    await asyncio.sleep(0.1)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert not alive("sleep 71.25")

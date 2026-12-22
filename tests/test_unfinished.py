"""What a turn did before it ended in the middle is known to whoever goes on, on either engine, so that nothing goes out twice."""

from __future__ import annotations

import asyncio
import time

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from oni.engine.base import TurnRequest
from oni.engine.record import TurnRecord
from oni.events import Event
from oni.policy import PreApproval

from .fake_codex import Rig, Session, tool
from .fakes import FakeClient, result
from .test_failover import limit_after, pair, run

SEND = "mcp__oni__send_imessage"
IM = tool("send_imessage", "recipient", "message")
A, B = {"recipient": "+85200000001", "message": "to A"}, {"recipient": "+85200000002", "message": "to B"}


async def out_of_plan(options, client):
    yield AssistantMessage(content=[TextBlock(text="limit")], model="m", error="rate_limit")
    yield result(text="limit", is_error=True)


def use(key: str, data: dict) -> ToolUseBlock:
    return ToolUseBlock(id=key, name=SEND, input=data)


def answer(key: str, text: str, error: bool = False) -> UserMessage:
    return UserMessage(content=[ToolResultBlock(tool_use_id=key, content=text, is_error=error)])


def sends(data: dict):
    async def script(s: Session) -> None:
        s.answer = await s.call("send_imessage", data)
        s.say("ok")
    return script


def two_sends(at_once: bool):
    """Claude asks for two sends in one message. Mohit says no to A and yes to B, and B goes out."""
    async def script(options, client):
        ask = lambda key, data: options.can_use_tool(SEND, data, ToolPermissionContext(tool_use_id=key))
        yield AssistantMessage(content=[use("a", A), use("b", B)], model="m")
        if at_once:
            no, yes = await asyncio.gather(ask("a", A), ask("b", B))
            yield answer("a", no.message, True)
        else:
            yield answer("a", (await ask("a", A)).message, True)
            yes = await ask("b", B)
        assert isinstance(yes, PermissionResultAllow)
        yield answer("b", "(done)")
        async for message in out_of_plan(options, client):
            yield message
    return script


@pytest.mark.parametrize("at_once", [True, False])
@pytest.mark.parametrize("standing", [(), (PreApproval("send_imessage", (B["recipient"],)),)])
async def test_a_no_to_one_message_is_not_pinned_on_the_other(at_once, standing) -> None:
    engine, codex = pair(two_sends(at_once), sends(B), IM)
    asked = []
    async for event in engine.run_turn(TurnRequest(codex.threads.create("t").id, "text both", pre_approved=standing)):
        if event.type == "approval_request":
            asked.append(event.data["input"]["recipient"])
            codex.approvals.resolve(event.data["id"], event.data["input"] == B)
    session = codex.codex.sessions[0]
    assert codex.tools.calls == [] and "already made this exact call" in session.answer  # B went out once, by Claude
    told = session.prompt.split("Do not make them again:\n")[1]
    assert "it did not run" in told.split("\n2. ")[0] and "it worked" in told.split("\n2. ")[1]
    assert asked.count(B["recipient"]) == (0 if standing else 1)


@pytest.mark.parametrize(("text", "is_error"), [("Error: Messages got an error: not signed in", False), ("MCP request timed out", True),
                                                ('{"result": "Error: the send timed out"}', False)])
async def test_an_error_is_not_handed_over_as_a_success_or_as_nothing(text, is_error) -> None:
    async def script(options, client):
        yield AssistantMessage(content=[use("a", A)], model="m")
        assert isinstance(await options.can_use_tool(SEND, A, ToolPermissionContext(tool_use_id="a")), PermissionResultAllow)
        yield answer("a", text, is_error)
        async for message in out_of_plan(options, client):
            yield message

    standing = (PreApproval("send_imessage", (A["recipient"],)),)
    engine, codex = pair(script, sends(A), IM)
    events = await run(engine, codex, clicks=[False], pre_approved=standing)
    cards = [e.data for e in events if e.type == "approval_request"]
    assert "may or may not have run" in codex.codex.sessions[0].prompt and codex.tools.calls == []
    assert len(cards) == 1 and "may have gone through" in cards[0]["reason"]  # the standing yes was used up by the first try
    engine, codex = pair(script, sends(A), IM)
    await run(engine, codex, clicks=[True], pre_approved=standing)
    assert codex.tools.calls == [("send_imessage", A)]  # a fresh yes is Mohit's to give


async def test_a_call_that_never_started_may_simply_be_made() -> None:
    async def script(options, client):
        yield AssistantMessage(content=[use("a", {"recipient": 5}), use("b", B)], model="m")
        yield answer("a", "<tool_use_error>InputValidationError: recipient must be a string</tool_use_error>", True)
        yield answer("b", "<tool_use_error>Error: No such tool available: x</tool_use_error>", True)
        async for message in out_of_plan(options, client):
            yield message

    engine, codex = pair(script, sends(B), IM)
    await run(engine, codex, clicks=[True])
    assert codex.codex.sessions[0].prompt.count("it did not run") == 2 and codex.tools.calls == [("send_imessage", B)]


def test_a_card_belongs_to_its_call_also_without_an_id() -> None:
    record = TurnRecord()
    for key, data in (("a", A), ("b", B)):
        record.note(Event("tool_use", {"id": key, "name": SEND, "input": data, "agent": None}))
    record.note(Event("approval_request", {"id": "card", "tool": SEND, "input": A}))
    record.note(Event("approval_resolved", {"id": "card", "approved": False}))
    assert [c.outcome for c in record.handover().calls] == ["refused", "unknown"]


# ---- the turn after a Codex turn that ended in the middle -------------------------------------------------------


def blocked(codex: Rig, yes: bool = True) -> None:
    codex.usage.update({"status": "rejected", "resetsAt": int(time.time()) + 3600} if yes else {"status": "allowed"})


async def hi(options, client):
    yield AssistantMessage(content=[TextBlock(text="hi")], model="m")
    yield result("sdk-1", "hi")


async def dies(s: Session) -> None:
    await s.call("send_imessage", A)
    s.die()
    await asyncio.sleep(30)


async def is_stopped(s: Session) -> None:
    s.say("I am sending it now.")
    await s.call("send_imessage", A)
    await asyncio.sleep(30)


@pytest.mark.parametrize("ending", [dies, is_stopped])
@pytest.mark.parametrize("next_engine", ["claude", "codex"])
async def test_the_next_turn_knows_what_a_cut_off_codex_turn_did(ending, next_engine) -> None:
    engine, codex = pair(hi, ending, IM)
    thread = codex.threads.create("t").id
    async for _ in engine.run_turn(TurnRequest(thread, "hello")):
        pass
    blocked(codex)
    async for event in engine.run_turn(TurnRequest(thread, "text A that I am late")):
        if event.type == "approval_request":
            codex.approvals.resolve(event.data["id"], True)
        if event.type == "tool_result" and ending is is_stopped:
            assert await engine.stop(thread)
    assert event.type == "error" and codex.tools.calls == [("send_imessage", A)]
    blocked(codex, next_engine == "codex")
    codex.codex.script = lambda s: asyncio.sleep(0, s.say("yes"))
    async for _ in engine.run_turn(TurnRequest(thread, "did that work?")):
        pass
    prompt = FakeClient.last.prompt if next_engine == "claude" else codex.codex.sessions[-1].prompt
    assert "send_imessage" in prompt and A["recipient"] in prompt and "it worked" in prompt and "text A that I am late" in prompt
    if next_engine == "claude":
        assert FakeClient.last.options.resume is None  # its old session knows nothing of this
    assert not codex.threads.get(thread).carryover  # told once


async def test_the_next_turn_knows_what_a_claude_that_died_did() -> None:
    async def script(options, client):
        if client.prompt.endswith("now?"):
            yield result("sdk-2", "ok")
            return
        yield AssistantMessage(content=[use("a", A)], model="m")
        yield answer("a", "(done)")
        raise RuntimeError("pipe closed")

    engine, codex = pair(script)
    thread = codex.threads.create("t").id
    codex.threads.add_carryover(thread, "Mohit: a kite plan")
    async for event in engine.run_turn(TurnRequest(thread, "text A")):
        pass
    assert event.data["kind"] == "engine"
    async for _ in engine.run_turn(TurnRequest(thread, "and now?")):
        pass
    assert "it worked" in FakeClient.last.prompt and FakeClient.last.prompt.count("a kite plan") == 1


async def test_what_was_carried_reaches_the_second_engine_once() -> None:
    engine, codex = pair(limit_after((SEND, A, "(done)")), sends(B), IM)
    thread = codex.threads.create("t").id
    codex.threads.add_carryover(thread, "Mohit: a kite plan")
    async for event in engine.run_turn(TurnRequest(thread, "go on")):
        if event.type == "approval_request":
            codex.approvals.resolve(event.data["id"], True)
    prompt = codex.codex.sessions[0].prompt
    assert prompt.count("a kite plan") == 1 and prompt.count(A["recipient"]) == 1 and not codex.threads.get(thread).carryover


async def test_a_card_is_taken_off_when_its_turn_dies() -> None:
    async def script(s: Session) -> None:
        asyncio.get_running_loop().call_later(0.05, s.die)
        await s.call("send_imessage", A)

    rig = Rig(script, IM)
    events = [e async for e in rig.engine.run_turn(TurnRequest(rig.threads.create("t").id, "x"))]
    kinds = [e.type for e in events]
    assert kinds.index("approval_request") < kinds.index("approval_resolved") < kinds.index("error") and rig.approvals.pending() == []

    async def claude(options, client):
        waiting = asyncio.create_task(options.can_use_tool(SEND, A, ToolPermissionContext(tool_use_id="a")))
        await asyncio.sleep(0.05)
        yield AssistantMessage(content=[use("a", A)], model="m")
        assert waiting
        raise RuntimeError("pipe closed")

    engine, codex = pair(claude)
    kinds = [e.type async for e in engine.run_turn(TurnRequest(codex.threads.create("t").id, "x"))]
    assert kinds.index("approval_request") < kinds.index("approval_resolved") < kinds.index("error")

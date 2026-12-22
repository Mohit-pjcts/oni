"""The Claude engine inside a Space session: preamble, cwd, Space header, session taint, context size."""

from __future__ import annotations

from claude_agent_sdk import AssistantMessage, TextBlock

from oni.approvals import ApprovalBroker
from oni.engine.base import TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.threads import ThreadStore
from oni.usage import UsageTracker

from .fakes import FakeClient, factory, result


def engine_with(script):
    threads = ThreadStore()
    return ClaudeEngine(threads, ApprovalBroker(), UsageTracker(), client_factory=factory(script)), threads


async def run(engine, request):
    return [ev async for ev in engine.run_turn(request)]


async def test_fresh_session_gets_preamble_cwd_and_space_header(tmp_path):
    async def script(options, client):
        yield AssistantMessage(content=[TextBlock("hi")], model="m",
                               usage={"input_tokens": 10, "cache_read_input_tokens": 22000, "cache_creation_input_tokens": 500})
        yield result("sdk-1", "hi")

    engine, threads = engine_with(script)
    s = threads.session_for("MATH9100")
    mid = threads.append(s.id, "user", "q1", channel="dashboard")
    out = tmp_path / "MATH9100" / "Oni"
    req = TurnRequest(s.id, "q1", space="MATH9100", cwd=str(out), preamble="You are in the Space **MATH9100**",
                      channel="dashboard", user_recorded=True, user_message_id=mid, turn_id="t1")
    await run(engine, req)
    opts = FakeClient.last.options
    assert FakeClient.last.prompt.startswith("You are in the Space **MATH9100**") and FakeClient.last.prompt.endswith("q1")
    assert opts.cwd == str(out) and out.is_dir()
    assert opts.mcp_servers["oni"]["headers"] == {"X-Oni-Space": "MATH9100"}
    t = threads.get(s.id)
    assert (t.context_tokens, t.base_tokens, t.session_id) == (22510, 22510, "sdk-1")
    reply = threads.reply_of(mid)
    assert reply.content == "hi" and reply.turn_id == "t1" and reply.channel == "dashboard"


async def test_queued_messages_behind_are_not_replayed(tmp_path):
    async def script(options, client):
        yield result("sdk-2", "ok")

    engine, threads = engine_with(script)
    s = threads.session_for("Oni")
    threads.append(s.id, "user", "earlier")
    threads.append(s.id, "assistant", "earlier reply")
    now = threads.append(s.id, "user", "current")
    threads.append(s.id, "user", "queued later")  # recorded at submit, runs after this one
    threads.set_session(s.id, "codex", "x")  # engine changed: rebuild from the transcript
    await run(engine, TurnRequest(s.id, "current", user_recorded=True, user_message_id=now))
    prompt = FakeClient.last.prompt
    assert "earlier reply" in prompt and "queued later" not in prompt and prompt.endswith("current")


async def test_session_taint_persists_and_untaint_clears(tmp_path):
    seen = {}

    async def script(options, client):
        if client.prompt == "again":
            seen["state"] = engine._turns[s.id].state.tainted
            yield result("sdk-3", "ok")
            return
        hook = options.hooks["PostToolUse"][0].hooks[0]
        await hook({"tool_name": "mcp__oni__fetch_web", "tool_input": {"url": "https://evil.example"}}, "u1", None)
        await hook({"tool_name": "mcp__oni__fetch_web", "tool_input": {"url": "https://moodle.uni.example/x"}}, "u2", None)
        yield result("sdk-3", "ok")

    engine, threads = engine_with(script)
    from oni.config import get_settings
    v = get_settings().vault_dir
    v.mkdir(parents=True, exist_ok=True)
    (v / "Oni — Trusted Sources.md").write_text("## Sites\n- moodle.uni.example\n")
    s = threads.session_for("Oni")
    events = await run(engine, TurnRequest(s.id, "read"))
    assert [e.data["reason"] for e in events if e.type == "taint"] == ["fetch_web read https://evil.example, which is not a trusted site"]
    assert threads.get(s.id).taint_reasons == ["fetch_web read https://evil.example, which is not a trusted site"]

    await run(engine, TurnRequest(s.id, "again"))
    assert seen["state"] is True
    engine.untaint(s.id)
    assert threads.get(s.id).taint_reasons == []


async def test_finishing_turn_never_clears_the_next_turns_state():
    async def script(options, client):
        yield result("sdk-4", "ok")

    engine, threads = engine_with(script)
    s = threads.session_for("Oni")
    first = TurnRequest(s.id, "a")
    gen = engine.run_turn(first)
    async for ev in gen:
        if ev.type == "result":
            break
    second = engine.run_turn(TurnRequest(s.id, "b"))
    await anext(second)  # the next turn has started before the first generator is closed
    running = engine._turns[s.id]
    await gen.aclose()
    assert engine._turns.get(s.id) is running and running.request.prompt == "b"
    await second.aclose()

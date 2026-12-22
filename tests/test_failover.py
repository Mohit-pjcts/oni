import json
import time

from oni.engine.base import TurnRequest
from oni.engine.codex import SAFE_TOOLS, CodexEngine
from oni.engine.failover import FailoverEngine
from oni.events import Event
from oni.policy import ALWAYS_ASK_ONI, TAINTED_ASK_ONI, _matches
from oni.threads import ThreadStore
from oni.tools.server import build_server
from oni.usage import UsageTracker

from .test_tools import make_ctx


async def collect(engine, request):
    return [e async for e in engine.run_turn(request)]


class Scripted:
    """An engine that replays fixed events and records what it was asked."""

    def __init__(self, name, events, store=None):
        self.name, self.events, self.store, self.requests = name, events, store, []

    async def run_turn(self, request):
        self.requests.append((request.prompt, request.user_recorded))
        if self.store and not request.user_recorded:
            self.store.append(request.thread_id, "user", request.prompt)
        for e in self.events:
            yield e

    async def stop(self, thread_id):
        return False


LIMIT = [
    Event("turn_started", {}),
    Event("error", {"kind": "rate_limit", "message": "limit", "resets_at": 123}),
    Event("result", {"is_error": True, "text": "limit"}),
]
OK = [Event("turn_started", {}), Event("text", {"text": "hi"}), Event("result", {"is_error": False, "text": "hi"})]


async def test_rate_limit_fails_over_and_holds_back_the_failed_attempt():
    store = ThreadStore()
    tid = store.create("t").id
    primary, fallback = Scripted("claude", LIMIT, store), Scripted("codex", OK, store)
    events = await collect(FailoverEngine(primary, fallback, UsageTracker()), TurnRequest(tid, "question"))
    types = [e.type for e in events]
    assert "error" not in types and types.count("result") == 1 and events[-1].data["text"] == "hi"
    switch = next(e for e in events if e.type == "engine_switch")
    assert switch.data == {"from": "claude", "to": "codex", "reason": "usage limit reached", "resets_at": 123}
    assert fallback.requests == [("question", True)]  # user message not recorded twice
    assert [m.content for m in store.messages(tid)] == ["question"]


async def test_other_errors_do_not_fail_over():
    boom = [Event("turn_started", {}), Event("error", {"kind": "engine", "message": "x"})]
    fallback = Scripted("codex", OK)
    events = await collect(FailoverEngine(Scripted("claude", boom), fallback, UsageTracker()), TurnRequest("t", "q"))
    assert events[-1].type == "error" and fallback.requests == []


async def test_a_known_active_limit_skips_the_primary():
    usage = UsageTracker()
    usage.update({"status": "rejected", "resetsAt": int(time.time()) + 3600})
    primary, fallback = Scripted("claude", OK), Scripted("codex", OK)
    events = await collect(FailoverEngine(primary, fallback, usage), TurnRequest("t", "q"))
    assert primary.requests == [] and events[0].data["reason"] == "usage limit still active"
    usage.update({"status": "rejected", "resetsAt": int(time.time()) - 5})  # window has reset: try Claude again
    await collect(FailoverEngine(primary, fallback, usage), TurnRequest("t", "q"))
    assert len(primary.requests) == 1


# ---- the Codex engine itself (event shapes captured from the real CLI, STEPS 12) -------------------------


def codex_stream(*events):
    async def runner(args, cwd, thread_id):
        runner.args = args
        for e in events:
            yield e
    return runner


REAL_SHAPE = [
    {"type": "thread.started", "thread_id": "cx-1"},
    {"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "Looking."}},
    {"type": "item.started", "item": {"id": "i1", "type": "mcp_tool_call", "server": "oni", "tool": "search_vault",
                                      "arguments": {"query": "sprocket"}, "result": None, "error": None, "status": "in_progress"}},
    {"type": "item.completed", "item": {"id": "i1", "type": "mcp_tool_call", "server": "oni", "tool": "search_vault",
                                        "arguments": {}, "result": {"content": [{"type": "text", "text": "ZX-4417 in Garage"}]},
                                        "error": None, "status": "completed"}},
    {"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "It is ZX-4417."}},
    {"type": "turn.completed", "usage": {}},
]


async def test_codex_engine_translates_events_and_persists_the_turn():
    store = ThreadStore()
    tid = store.create("t").id
    store.append(tid, "user", "earlier question")
    store.append(tid, "assistant", "earlier answer")
    runner = codex_stream(*REAL_SHAPE)
    events = await collect(CodexEngine(store, runner=runner), TurnRequest(tid, "part number?"))
    assert [e.type for e in events] == ["turn_started", "text", "tool_use", "tool_result", "text", "result"]
    assert events[2].data["name"] == "mcp__oni__search_vault"
    assert events[3].data == {"id": "i1", "ok": True, "preview": "ZX-4417 in Garage"}
    assert events[-1].data["text"] == "It is ZX-4417."
    assert [m.content for m in store.messages(tid)] == ["earlier question", "earlier answer", "part number?", "It is ZX-4417."]
    assert store.get(tid).engine == "codex" and store.get(tid).session_id == "cx-1"
    prompt = runner.args[-1]  # the whole prior conversation is replayed into the prompt
    assert "earlier question" in prompt and "earlier answer" in prompt and "part number?" in prompt


async def test_codex_command_is_isolated_and_pre_approves_only_the_allowlist():
    store = ThreadStore()
    tid = store.create("t").id
    runner = codex_stream({"type": "thread.started", "thread_id": "x"}, {"type": "item.completed", "item": {"id": "a", "type": "agent_message", "text": "ok"}})
    await collect(CodexEngine(store, runner=runner), TurnRequest(tid, "hi", model="gpt-x"))
    args = runner.args
    assert "--ignore-user-config" in args and "--ephemeral" in args
    assert args[args.index("-s") + 1] == "workspace-write"
    assert 'mcp_servers.oni.default_tools_approval_mode="approve"' in args
    enabled = next(a for a in args if a.startswith("mcp_servers.oni.enabled_tools="))
    assert json.loads(enabled.split("=", 1)[1]) == list(SAFE_TOOLS)
    assert args[args.index("-m") + 1] == "gpt-x"


async def test_codex_failure_without_output_is_an_error_event_and_not_stored():
    store = ThreadStore()
    tid = store.create("t").id
    runner = codex_stream({"type": "thread.started", "thread_id": "x"}, {"type": "turn.failed", "error": {"message": "not logged in"}})
    events = await collect(CodexEngine(store, runner=runner), TurnRequest(tid, "hi"))
    assert events[-1].type == "error" and "not logged in" in events[-1].data["message"]
    assert [m.role for m in store.messages(tid)] == ["user"]


async def test_failed_claude_turn_leaves_no_error_text_in_the_transcript():
    """Regression: a rate-limit error's text used to be stored as an assistant message."""
    from claude_agent_sdk import AssistantMessage, TextBlock

    from .fakes import result
    from .test_engine import collect as collect_claude
    from .test_engine import make_engine

    async def script(options, client):
        yield AssistantMessage(content=[TextBlock(text="You've hit your limit")], model="m", error="rate_limit")
        yield result(text="You've hit your limit", is_error=True)

    engine, threads, _ = make_engine(script)
    t = threads.create("t")
    events = await collect_claude(engine, t.id, "do it")
    assert any(e.type == "error" and e.data["kind"] == "rate_limit" for e in events)
    assert [(m.role, m.content) for m in threads.messages(t.id)] == [("user", "do it")]


def test_safe_tool_allowlist_contains_nothing_that_sends_spends_or_deletes_externally():
    for name in SAFE_TOOLS:
        assert not _matches(name, ALWAYS_ASK_ONI), name
        assert not _matches(name, TAINTED_ASK_ONI), name


async def test_every_allowlisted_tool_exists_on_the_tool_server(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    registered = {t.name for t in await build_server(ctx).list_tools()}
    assert set(SAFE_TOOLS) <= registered, set(SAFE_TOOLS) - registered


async def codex_run(*events):
    store = ThreadStore()
    tid = store.create("t").id
    events = await collect(CodexEngine(store, runner=codex_stream(*events)), TurnRequest(tid, "hi"))
    return [e.type for e in events], events[-1].data, [m.role for m in store.messages(tid)]


SAID = {"type": "item.completed", "item": {"id": "a", "type": "agent_message", "text": "Let me look."}}


async def test_codex_dying_after_partial_text_is_an_error_and_the_text_is_not_a_reply():
    types, last, roles = await codex_run(SAID, {"type": "error", "message": "codex timed out after 900s"})
    assert types == ["turn_started", "text", "error"] and "timed out" in last["message"] and roles == ["user"]


async def test_codex_that_says_nothing_is_an_error():
    types, last, roles = await codex_run()
    assert types == ["turn_started", "error"] and "without an answer" in last["message"] and roles == ["user"]


async def test_a_dropped_connection_codex_recovered_from_is_not_a_failure():
    types, last, roles = await codex_run({"type": "error", "message": "Reconnecting... 1/5"}, SAID, {"type": "turn.completed", "usage": {}})
    assert types == ["turn_started", "text", "result"] and last["is_error"] is False and roles == ["user", "assistant"]


async def test_a_codex_process_that_exits_with_an_error_code_is_an_error(tmp_path, monkeypatch):
    fake = tmp_path / "bin" / "codex"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nprintf '%s\\n' '" + json.dumps(SAID) + "'\nexit 7\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    store = ThreadStore()
    tid = store.create("t").id
    events = await collect(CodexEngine(store), TurnRequest(tid, "hi"))
    assert [e.type for e in events] == ["turn_started", "text", "error"] and "7" in events[-1].data["message"]


async def test_a_codex_turn_mohit_stopped_is_cancelled_not_a_crash(tmp_path, monkeypatch):
    import asyncio

    fake = tmp_path / "bin" / "codex"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nprintf '%s\\n' '" + json.dumps(SAID) + "'\nexec sleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    store = ThreadStore()
    tid, engine = store.create("t").id, CodexEngine(store)
    events = []
    async for e in engine.run_turn(TurnRequest(tid, "hi")):
        events.append(e)
        if e.type == "text":
            assert await engine.stop(tid)
    assert events[-1].type == "error" and events[-1].data["kind"] == "cancelled"
    await asyncio.sleep(0)

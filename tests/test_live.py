"""A Space's Claude process stays alive between messages, and carries nothing over but its own conversation."""

from __future__ import annotations

import asyncio

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    SystemMessage,
    TextBlock,
)

from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.engine import live
from oni.engine.base import NEW, TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.engine.failover import FailoverEngine
from oni.outage import OutageMonitor
from oni.policy import PreApproval
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker

from .fakes import FakeClient, factory, result

SEND = "mcp__oni__send_imessage"
MAIL = "mcp__oni__send_email"
WRITE = "Write"
OUTSIDE = {"file_path": "/etc/oni-test", "content": "x"}  # allowed only by a click once the session is tainted


@pytest.fixture(autouse=True)
def count_processes():
    FakeClient.started.clear()


def started() -> int:
    return len(FakeClient.started)


def session_of(client) -> str:
    """Like the CLI: a resumed session keeps its id, a new process without one starts its own."""
    return client.options.resume or f"sdk-{FakeClient.started.index(client)}"


async def answer(options, client):
    yield AssistantMessage(content=[TextBlock(text=f"re: {client.prompt}")], model="m")
    yield result(session_of(client), f"re: {client.prompt}")


def make(script=answer, broker=None, usage=None):
    threads = ThreadStore()
    return ClaudeEngine(threads, broker or ApprovalBroker(), usage or UsageTracker(), client_factory=factory(script)), threads


async def say(engine, thread_id, text, **kw):
    return [ev async for ev in engine.run_turn(TurnRequest(thread_id, text, **kw))]


def kinds(events):
    return [e.type for e in events]


async def read_the_web(options, where="https://evil.example"):
    await options.hooks["PostToolUse"][0].hooks[0]({"tool_name": "mcp__oni__fetch_web", "tool_input": {"url": where}}, "u", None)


class Agentless:
    tool_use_id = "t"
    agent_id = None


# ------------------------------------------------------------ kept and reused


async def test_the_next_message_goes_to_the_same_process():
    engine, threads = make()
    s = threads.session_for("Kites")
    for text in ("one", "two", "three"):
        events = await say(engine, s.id, text)
        assert events[-1].data["text"] == f"re: {text}"
    assert started() == 1 and FakeClient.last.prompts == ["one", "two", "three"]  # no replay, no repeated preamble
    assert [m.content for m in threads.messages(s.id)] == ["one", "re: one", "two", "re: two", "three", "re: three"]
    await engine.close()
    assert FakeClient.last.closed


@pytest.mark.parametrize("kw", [{"background": True}, {"pre_approved": (PreApproval("send_email", ("me@x.com",)),)},
                                {"allowlist": ("search_vault",)}])
async def test_a_job_or_a_pre_approved_task_never_shares_a_process(kw):
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "chat")
    chat = FakeClient.last
    await say(engine, s.id, "task", **kw)
    assert started() == 2 and chat.closed and FakeClient.last.closed  # nor does it leave one behind
    await say(engine, s.id, "chat again")
    assert started() == 3
    await engine.close()


async def test_threads_that_are_not_a_space_keep_nothing():
    engine, threads = make()
    await say(engine, threads.create(kind="brief").id, "hi")
    assert FakeClient.last.closed


# ------------------------------------------------------------ isolation


async def test_two_spaces_never_share_a_process_or_its_settings(tmp_path):
    engine, threads = make()
    a, b = threads.session_for("Kites"), threads.session_for("Tea")
    for s, folder in ((a, "a"), (b, "b"), (a, "a"), (b, "b")):
        await say(engine, s.id, f"for {s.id}", space=s.project_id, cwd=str(tmp_path / folder))
    one, two = FakeClient.started
    assert set(one.prompts) == {f"for {a.id}"} and set(two.prompts) == {f"for {b.id}"}
    assert one.options.mcp_servers["oni"]["headers"] == {"X-Oni-Space": "Kites"} and one.options.cwd == str(tmp_path / "a")
    assert two.options.mcp_servers["oni"]["headers"] == {"X-Oni-Space": "Tea"} and two.options.cwd == str(tmp_path / "b")
    await engine.close()


async def test_taint_in_one_space_does_not_reach_another_kept_process():
    verdicts = {}

    async def script(options, client):
        if client.prompt == "read":
            await read_the_web(options)
        else:
            verdicts[client.prompt] = await options.can_use_tool(MAIL, {"to": ["me@x.com"], "subject": "s", "body": "b"}, Agentless())
        yield result(session_of(client))

    broker = ApprovalBroker(timeout_s=0.02)
    engine, threads = make(script, broker)
    a, b = threads.session_for("Kites"), threads.session_for("Tea")
    await say(engine, a.id, "read")
    await say(engine, b.id, "clean")
    await say(engine, a.id, "dirty")
    assert started() == 2
    assert engine.threads.get(a.id).taint_reasons and not engine.threads.get(b.id).taint_reasons
    assert all(isinstance(v, PermissionResultDeny) for v in verdicts.values())  # a send asks either way, and nobody answered
    await engine.close()


async def test_taint_carries_into_the_next_message_of_the_same_process_and_untaint_clears_it():
    states = []

    async def script(options, client):
        states.append((client.prompt, engine._turns[s.id].state.tainted, await options.can_use_tool(WRITE, OUTSIDE, Agentless())))
        if client.prompt == "read":
            await read_the_web(options)
        yield result(session_of(client))

    engine, threads = make(script, ApprovalBroker(timeout_s=0.02))
    s = threads.session_for("Kites")
    await say(engine, s.id, "read")
    events = await say(engine, s.id, "write")
    assert "approval_request" not in kinds(events)
    engine.untaint(s.id)
    await say(engine, s.id, "write again")
    assert started() == 1
    assert [(p, t, type(v)) for p, t, v in states] == [
        ("read", False, PermissionResultAllow), ("write", True, PermissionResultAllow), ("write again", False, PermissionResultAllow)]
    await engine.close()


async def test_clearing_taint_does_not_release_an_ordinary_email_card():
    async def script(options, client):
        if client.prompt == "read":
            await read_the_web(options)
        else:
            client.verdict = await options.can_use_tool(MAIL, {"to": ["a@b.c"], "subject": "s", "body": "b"}, Agentless())
        yield result(session_of(client))

    engine, threads = make(script)
    s = threads.session_for("Kites")
    await say(engine, s.id, "read")
    async for event in engine.run_turn(TurnRequest(s.id, "email")):
        if event.type == "approval_request":
            assert engine.untaint(s.id) == 0
            engine.approvals.resolve(event.data["id"], True)
    assert started() == 1 and isinstance(FakeClient.last.verdict, PermissionResultAllow)
    await engine.close()


async def test_the_trusted_sources_are_read_again_for_every_message():
    async def script(options, client):
        await read_the_web(options, "https://kites.example/a")
        yield result(session_of(client))

    engine, threads = make(script)
    vault = get_settings().vault_dir
    vault.mkdir(parents=True, exist_ok=True)
    note = vault / "Oni — Trusted Sources.md"
    note.write_text("## Sites\n- kites.example\n")
    s = threads.session_for("Kites")
    assert "taint" not in kinds(await say(engine, s.id, "one"))
    note.write_text("## Sites\n- other.example\n")
    assert "taint" in kinds(await say(engine, s.id, "two")) and started() == 1
    await engine.close()


async def test_nothing_may_act_while_no_turn_runs_and_late_reads_still_taint():
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    options = FakeClient.last.options
    assert isinstance(await options.can_use_tool("mcp__oni__search_vault", {"query": "x"}, Agentless()), PermissionResultDeny)
    refused = await options.hooks["PreToolUse"][0].hooks[0]({"tool_name": "Read", "tool_input": {}}, "u", None)
    assert refused["hookSpecificOutput"]["permissionDecision"] == "deny"
    await read_the_web(options)
    assert threads.get(s.id).taint_reasons  # the next message starts tainted
    await engine.close()


@pytest.mark.parametrize("change", [{"cwd": "other"}, {"space": "Tea"}, {"model": "opus"}])
async def test_anything_fixed_at_the_start_needs_a_new_process(tmp_path, change):
    engine, threads = make()
    s = threads.session_for("Kites")
    base = {"cwd": str(tmp_path / "one"), "space": "Kites", "model": "sonnet"}
    await say(engine, s.id, "one", **base)
    old = FakeClient.last
    changed = {**base, **{k: str(tmp_path / v) if k == "cwd" else v for k, v in change.items()}}
    await say(engine, s.id, "two", **changed)
    assert started() == 2 and old.closed and FakeClient.last.options.resume == "sdk-0"  # the same conversation goes on
    await engine.close()


async def test_a_changed_prompt_or_a_new_day_needs_a_new_process(monkeypatch):
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    monkeypatch.setattr("oni.engine.claude._prompt", lambda name: "You are someone new.")
    await say(engine, s.id, "two")
    assert started() == 2 and FakeClient.last.options.system_prompt == "You are someone new."

    class Tomorrow(live.datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + live_day

    from datetime import timedelta
    live_day = timedelta(days=1)
    monkeypatch.setattr(live, "datetime", Tomorrow)
    await say(engine, s.id, "three")
    assert started() == 3
    await engine.close()


# ------------------------------------------------------------ the conversation changes under it


async def test_a_new_session_of_the_space_gets_a_new_process():
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    threads.close_session(s.id)
    fresh = threads.session_for("Kites")
    await say(engine, fresh.id, "two", preamble="You are in the Space **Kites**")
    assert fresh.id != s.id and started() == 2 and FakeClient.last.options.resume is None
    assert FakeClient.last.prompt.startswith("You are in the Space")
    await engine.close()


async def test_carryover_reaches_the_live_process_once():
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    threads.set_carryover(s.id, "Mohit: a message that was moved here")
    await say(engine, s.id, "two")
    await say(engine, s.id, "three")
    assert started() == 1 and "moved here" in FakeClient.last.prompts[1] and "moved here" not in FakeClient.last.prompts[2]
    await engine.close()


async def test_after_codex_answered_claude_starts_again_from_the_transcript():
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    old = FakeClient.last
    threads.append(s.id, "user", "while Claude was out")
    threads.append(s.id, "assistant", "Codex here", engine="codex")
    threads.set_session(s.id, "codex", "codex-1")
    await say(engine, s.id, "two")
    assert old.closed and started() == 2 and "Codex here" in FakeClient.last.prompt
    await engine.close()


async def test_stop_ends_the_process_and_the_next_message_resumes_in_a_new_one():
    async def script(options, client):
        if client.prompt == "long":
            while not client.interrupted:
                await asyncio.sleep(0)
            yield result(session_of(client), "", is_error=True)
            return
        yield result(session_of(client))

    engine, threads = make(script)
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    run = asyncio.create_task(say(engine, s.id, "long"))
    while FakeClient.last.prompt != "long":
        await asyncio.sleep(0)
    assert await engine.stop(s.id)
    assert [e.data["kind"] for e in await run if e.type == "error"] == ["cancelled"]
    assert FakeClient.last.closed
    await say(engine, s.id, "two")
    assert started() == 2 and FakeClient.last.options.resume == "sdk-0"
    assert await engine.stop(s.id) is False  # an idle process is not a running turn
    await engine.close()


# ------------------------------------------------------------ warming up


async def test_a_warmed_process_takes_the_next_message_of_its_session(tmp_path):
    engine, threads = make()
    s = threads.session_for("Kites")
    where = {"space": "Kites", "cwd": str(tmp_path / "k")}
    await say(engine, s.id, "one", **where)
    assert await engine.warm(TurnRequest(s.id, "", **where)) is False  # it already has one waiting
    await engine.close()
    assert await engine.warm(TurnRequest(s.id, "", **where)) is True
    await asyncio.sleep(0)
    assert started() == 2 and FakeClient.last.prompt is None and FakeClient.last.options.resume == "sdk-0"
    refused = await FakeClient.last.options.can_use_tool("mcp__oni__search_vault", {"query": "x"}, Agentless())
    assert isinstance(refused, PermissionResultDeny)
    assert (await say(engine, s.id, "two", **where))[-1].data["text"] == "re: two" and started() == 2
    assert [m.content for m in threads.messages(s.id)] == ["one", "re: one", "two", "re: two"]
    await engine.close()


NEW_ONE = {"space": "Kites"}


async def test_a_session_that_does_not_exist_yet_finds_a_process_ready():
    engine, threads = make()
    assert await engine.warm(TurnRequest(NEW, "", **NEW_ONE)) is True
    assert await engine.warm(TurnRequest(NEW, "", **NEW_ONE)) is False  # one is enough
    await asyncio.sleep(0)
    assert started() == 1 and FakeClient.last.prompt is None and not threads.list()
    options = FakeClient.last.options
    assert isinstance(await options.can_use_tool("mcp__oni__search_vault", {"query": "x"}, Agentless()), PermissionResultDeny)
    s = threads.session_for("Kites")
    for text in ("one", "two"):
        assert (await say(engine, s.id, text, preamble="You are in the Space **Kites**", **NEW_ONE))[-1].data["text"].endswith(text)
    first, second = FakeClient.last.prompts
    assert started() == 1 and first.startswith("You are in the Space") and second == "two"  # from now on it is this session's
    assert threads.get(s.id).session_id == "sdk-0"
    await engine.close()


async def test_a_session_that_has_not_been_answered_yet_uses_the_same_kind_of_process():
    engine, threads = make()
    s = threads.session_for("Kites")
    threads.append(s.id, "user", "moved here")
    assert await engine.warm(TurnRequest(s.id, "", **NEW_ONE)) is True and s.id not in engine._live
    assert "re: " in (await say(engine, s.id, "one", **NEW_ONE))[-1].data["text"] and started() == 1
    assert "moved here" in FakeClient.last.prompt
    await engine.close()


@pytest.mark.parametrize("change", [{"space": "Tea"}, {"cwd": "elsewhere"}, {"model": "opus"}, {"background": True}, {"allowlist": ("search_vault",)},
                                    {"pre_approved": (PreApproval("send_email", ("me@x.com",)),)}])
async def test_a_ready_process_is_only_for_a_new_conversation_exactly_like_it(tmp_path, change):
    engine, threads = make()
    where = {**NEW_ONE, "cwd": str(tmp_path / "k")}
    await engine.warm(TurnRequest(NEW, "", **where))
    await asyncio.sleep(0)
    ready = FakeClient.last
    asked = {**where, **{k: str(tmp_path / v) if k == "cwd" else v for k, v in change.items()}}
    await say(engine, threads.session_for("Any").id, "one", **asked)
    assert started() == 2 and ready.prompt is None
    await engine.close()


async def test_a_session_with_a_past_never_takes_the_process_for_a_new_one():
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one", **NEW_ONE)
    await engine.close()
    await engine.warm(TurnRequest(NEW, "", **NEW_ONE))
    await say(engine, s.id, "two", **NEW_ONE)
    assert started() == 3 and FakeClient.last.options.resume == "sdk-0" and FakeClient.started[1].prompt is None
    await engine.close()


async def test_a_used_process_is_never_given_to_a_new_session():
    engine, threads = make()
    await engine.warm(TurnRequest(NEW, "", **NEW_ONE))
    a = threads.session_for("Kites")
    await say(engine, a.id, "one", **NEW_ONE)
    threads.close_session(a.id)
    await say(engine, threads.session_for("Kites").id, "two", **NEW_ONE)
    assert started() == 2 and FakeClient.started[0].prompts == ["one"]
    await engine.close()


async def test_the_turn_that_takes_a_ready_process_brings_its_own_taint_and_cards():
    seen = []

    async def script(options, client):
        seen.append((engine._turns[s.id].state.tainted, type(await options.can_use_tool(WRITE, OUTSIDE, Agentless()))))
        if client.prompt == "one":
            await read_the_web(options)
        yield result(session_of(client))

    engine, threads = make(script, ApprovalBroker(timeout_s=0.02))
    await engine.warm(TurnRequest(NEW, "", **NEW_ONE))
    s = threads.session_for("Kites")
    threads.add_taint(s.id, "a page from a stranger")  # tainted before it was ever answered: a message moved here, say
    assert "approval_request" not in kinds(await say(engine, s.id, "one", **NEW_ONE))
    assert seen == [(True, PermissionResultAllow)] and started() == 1
    await engine.warm(TurnRequest(NEW, "", space="Tea"))
    other, s = s, threads.session_for("Tea")
    await say(engine, s.id, "two", space="Tea")
    assert seen[1:] == [(False, PermissionResultAllow)] and threads.get(other.id).taint_reasons and not threads.get(s.id).taint_reasons
    await engine.close()


async def test_only_one_process_waits_on_a_guess_and_conversations_keep_theirs():
    engine, threads = make()
    a, b = threads.session_for("Kites"), threads.session_for("Tea")
    for s in (a, b):
        await say(engine, s.id, "one", space=s.project_id)
    for space in ("Harbour", "Bread", "Clay"):
        assert await engine.warm(TurnRequest(NEW, "", space=space))
        await asyncio.sleep(0.01)
    assert [c.closed for c in FakeClient.started] == [False, False, True, True, False]
    await say(engine, a.id, "two", space="Kites")
    await say(engine, threads.session_for("Clay").id, "one", space="Clay")
    assert started() == 5 and len(engine._live._idle) == 3
    await engine.close()
    assert all(c.closed for c in FakeClient.started)


async def test_a_ready_process_that_died_costs_nothing_but_the_wait():
    engine, threads = make()
    await engine.warm(TurnRequest(NEW, "", **NEW_ONE))
    await asyncio.sleep(0)
    FakeClient.last.die()
    await asyncio.sleep(0.01)
    assert await engine.warm(TurnRequest(NEW, "", **NEW_ONE)) is True  # and is replaced as soon as anyone asks again
    await asyncio.sleep(0)
    FakeClient.last.die()
    events = await say(engine, threads.session_for("Kites").id, "one", **NEW_ONE)
    assert "error" not in kinds(events) and events[-1].data["text"] == "re: one" and started() == 3
    await engine.close()


async def test_a_warmed_process_carries_the_sessions_taint_and_is_not_used_when_it_does_not_fit(tmp_path):
    states = []

    async def script(options, client):
        states.append(engine._turns[s.id].state.tainted)
        yield result(session_of(client))

    engine, threads = make(script)
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    await engine.close()
    await engine.warm(TurnRequest(s.id, ""))
    threads.add_taint(s.id, "a page from a stranger")  # after the process started
    await say(engine, s.id, "two")
    assert states == [False, True] and started() == 2
    await engine.close()
    await engine.warm(TurnRequest(s.id, ""))
    await asyncio.sleep(0)
    warmed = FakeClient.last
    await say(engine, s.id, "three", cwd=str(tmp_path / "elsewhere"))
    assert warmed.closed and warmed.prompt is None and started() == 4
    await engine.close()


async def test_a_warmed_process_that_never_started_costs_nothing_but_the_wait():
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    await engine.close()
    good, engine._client_factory = engine._client_factory, lambda options: (_ for _ in ()).throw(RuntimeError("no such program"))
    assert await engine.warm(TurnRequest(s.id, ""))
    engine._client_factory = good
    events = await say(engine, s.id, "two")
    assert "error" not in kinds(events) and events[-1].data["text"] == "re: two"
    await engine.close()


async def test_nothing_is_warmed_while_a_turn_runs_or_when_codex_has_the_session():
    async def script(options, client):
        if client.prompt == "long":
            assert await engine.warm(TurnRequest(s.id, "")) is False
        yield result(session_of(client))

    engine, threads = make(script)
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    assert "error" not in kinds(await say(engine, s.id, "long")) and started() == 1
    await engine.close()
    threads.set_session(s.id, "codex", "codex-1")
    assert await engine.warm(TurnRequest(s.id, "")) is False
    engine.usage.snapshot.status = "rejected"
    fallback = make()[0]
    assert await FailoverEngine(engine, fallback, engine.usage).warm(TurnRequest(s.id, "")) is False


# ------------------------------------------------------------ dying, limits, shutdown


async def test_a_process_that_died_while_idle_is_replaced_without_a_word():
    usage = UsageTracker()
    usage.outage = OutageMonitor(None, None)
    engine, threads = make(usage=usage)
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    FakeClient.last.die()
    await asyncio.sleep(0.01)
    events = await say(engine, s.id, "two")
    assert "error" not in kinds(events) and events[-1].data["text"] == "re: two"
    assert started() == 2 and usage.outage.state() is None
    assert [m.content for m in threads.messages(s.id)] == ["one", "re: one", "two", "re: two"]
    await engine.close()


@pytest.mark.parametrize("words", [[], [SystemMessage(subtype="init", data={"apiKeySource": "none"})]])
async def test_a_process_that_dies_on_the_message_is_retried_only_if_it_said_nothing(words):
    async def script(options, client):
        if client.prompt == "two" and client is FakeClient.started[0]:
            for w in words:
                yield w
            raise RuntimeError("pipe closed")
        async for m in answer(options, client):
            yield m

    engine, threads = make(script)
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    assert (await say(engine, s.id, "two"))[-1].data["text"] == "re: two"
    await engine.close()


async def test_a_message_that_was_being_answered_is_never_sent_twice():
    async def script(options, client):
        yield AssistantMessage(content=[TextBlock(text="Sending it now")], model="m")
        if client.prompt == "two":
            raise RuntimeError("pipe closed")
        yield result(session_of(client))

    engine, threads = make(script)
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    events = await say(engine, s.id, "two")
    assert kinds(events).count("error") == 1 and started() == 1 and FakeClient.last.closed
    await engine.close()


async def test_a_failed_turn_or_a_stray_word_retires_the_process():
    async def script(options, client):
        yield result(session_of(client), "limit", is_error=client.prompt == "fails")
        if client.prompt == "chatty":
            yield AssistantMessage(content=[TextBlock(text="one more thing")], model="m")

    engine, threads = make(script)
    s = threads.session_for("Kites")
    for text in ("fails", "chatty", "fine"):
        events = await say(engine, s.id, text)
        await asyncio.sleep(0.01)
        assert "one more thing" not in str([e.data for e in events])
    assert started() == 3
    await engine.close()


async def test_an_idle_process_ends_by_itself(monkeypatch):
    monkeypatch.setattr(live, "IDLE_S", 0.03)
    engine, threads = make()
    s = threads.session_for("Kites")
    await say(engine, s.id, "one")
    assert not FakeClient.last.closed
    await asyncio.sleep(0.06)
    assert FakeClient.last.closed and not engine._live._idle
    await say(engine, s.id, "two")
    assert started() == 2
    await engine.close()


async def test_only_a_few_processes_wait_and_the_oldest_goes_first():
    engine, threads = make()
    sessions = [threads.session_for(f"Space {i}") for i in range(live.MAX_IDLE + 1)]
    for s in sessions[:-1]:
        await say(engine, s.id, "one")
    await say(engine, sessions[0].id, "two")  # used again, so no longer the oldest
    await say(engine, sessions[-1].id, "one")
    await asyncio.sleep(0.01)
    assert [c.closed for c in FakeClient.started] == [False, True] + [False] * (live.MAX_IDLE - 1)
    await engine.close()
    assert all(c.closed for c in FakeClient.started)


async def test_the_server_ends_the_waiting_processes_on_its_way_down():
    engine, threads = make()
    turns = TurnManager(FailoverEngine(engine, make()[0], engine.usage))
    await turns.start(TurnRequest(threads.session_for("Kites").id, "one")).task
    assert not FakeClient.last.closed
    await turns.shutdown()
    assert FakeClient.last.closed


async def test_a_turn_cut_off_by_the_shutdown_takes_its_process_with_it():
    async def script(options, client):
        await asyncio.Event().wait()
        yield result()

    engine, threads = make(script)
    turns = TurnManager(engine)
    turns.start(TurnRequest(threads.session_for("Kites").id, "one"))
    while not started() or FakeClient.last.prompt is None:
        await asyncio.sleep(0)
    await turns.shutdown()
    assert FakeClient.last.closed


async def test_the_next_message_waits_until_the_one_before_has_let_go_of_the_session():
    engine, threads = make()
    s = threads.session_for("Kites")
    first = engine.run_turn(TurnRequest(s.id, "one"))
    async for event in first:
        if event.type == "result":
            break  # the caller moves on before the first turn has finished cleaning up
    events = await say(engine, s.id, "two")
    await first.aclose()
    assert events[-1].data["text"] == "re: two" and started() == 1
    assert (await say(engine, s.id, "three"))[-1].data["text"] == "re: three" and started() == 1
    await engine.close()

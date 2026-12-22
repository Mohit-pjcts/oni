"""Outages: noticing, telling Mohit exactly once, pausing background work, checking for recovery."""

from __future__ import annotations

import asyncio
import logging

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

from oni import quick
from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.engine.failover import FailoverEngine
from oni.events import Event
from oni.jobs import run_job
from oni.notify import Notifier, tell
from oni.outage import OutageMonitor, failure_kind, redact
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker

from .fake_codex import Rig as Codex
from .fakes import factory, result

LOGIN_TEXT = "Failed to authenticate: OAuth session expired and could not be refreshed"  # the CLI's real words
MIN = 60


class Phone:
    configured = True

    def __init__(self, ok: bool = True) -> None:
        self.sent: list[str] = []
        self.ok = ok
        self.calls = 0

    def notify(self, text: str) -> str:
        self.calls += 1
        if not self.ok:
            return "Error: could not send the notification: Messages is not running"
        self.sent.append(text)
        return "Notified Mohit."


class Rig:
    """A monitor on a fake clock with a scripted probe."""

    def __init__(self, tmp_path, phone: Phone | None = None) -> None:
        self.now, self.path = 1_000_000.0, tmp_path / "outage.sqlite"
        self.phone = phone or Phone()
        self.answer: tuple[str, str] | None = ("login", LOGIN_TEXT)
        self.probes: list[float] = []
        self.monitor = self.open()

    def open(self) -> OutageMonitor:
        return OutageMonitor(self.phone, self.probe, self.path, clock=lambda: self.now)

    async def probe(self):
        self.probes.append(self.now)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def rig(tmp_path) -> Rig:
    return Rig(tmp_path)


# ---- the monitor ------------------------------------------------------------------------------------


async def test_a_login_failure_is_an_outage_at_once_and_is_announced_once(rig: Rig) -> None:
    assert rig.monitor.state() is None
    for _ in range(800):
        rig.monitor.failed("login", LOGIN_TEXT)
    assert rig.monitor.state() == {"kind": "login", "since": rig.now, "message": LOGIN_TEXT, "next_probe_at": rig.now + 5 * MIN}
    assert rig.phone.sent == []  # reporting never does I/O
    for _ in range(3):
        await rig.monitor.tick()
    assert len(rig.phone.sent) == 1 and "claude auth login" in rig.phone.sent[0]
    rig.monitor.succeeded()
    assert rig.monitor.state() is None
    for _ in range(3):
        await rig.monitor.tick()
    assert len(rig.phone.sent) == 2 and "again" in rig.phone.sent[1]


async def test_engine_failures_need_three_in_a_row(rig: Rig) -> None:
    rig.monitor.failed("engine", "x")
    rig.monitor.failed("engine", "x")
    rig.monitor.succeeded()
    rig.monitor.failed("engine", "x")
    rig.monitor.failed("engine", "x")
    assert rig.monitor.state() is None
    rig.monitor.failed("engine", "Control request timeout: initialize")
    assert rig.monitor.state()["kind"] == "engine"


async def test_an_engine_outage_becomes_a_login_one_without_a_second_message(rig: Rig) -> None:
    for _ in range(3):
        rig.monitor.failed("engine", "x")
    await rig.monitor.tick()
    rig.monitor.failed("login", LOGIN_TEXT)
    await rig.monitor.tick()
    assert rig.monitor.state()["kind"] == "login" and len(rig.phone.sent) == 1
    rig.monitor.failed("engine", "x")  # never back to the vaguer diagnosis
    assert rig.monitor.state()["kind"] == "login" and rig.monitor.state()["message"] == LOGIN_TEXT


async def test_a_restart_neither_forgets_nor_announces_twice(rig: Rig) -> None:
    rig.monitor.failed("engine", "x")
    rig.monitor.failed("engine", "x")
    second = rig.open()
    second.failed("engine", "x")  # the count survived
    await second.tick()
    third = rig.open()
    assert third.state()["since"] == rig.now
    await third.tick()
    assert len(rig.phone.sent) == 1
    third.succeeded()
    await rig.open().tick()
    await rig.open().tick()
    assert len(rig.phone.sent) == 2


async def test_probes_back_off_and_a_good_one_ends_the_outage(rig: Rig) -> None:
    start = rig.now
    rig.monitor.failed("login", LOGIN_TEXT)
    for _ in range(4 * 60 * 2):  # four hours of 30 s ticks
        await rig.monitor.tick()
        rig.now += 30
    assert [round((t - start) / MIN) for t in rig.probes] == [5, 15, 35, 75, 135, 195]
    rig.answer = None
    rig.now += 60 * MIN
    await rig.monitor.tick()
    assert rig.monitor.state() is None and len(rig.phone.sent) == 2  # the clear message goes out with the same tick


async def test_a_usage_limit_answer_ends_the_outage_and_a_crashing_probe_does_not(rig: Rig) -> None:
    rig.monitor.failed("login", LOGIN_TEXT)
    rig.now += 5 * MIN
    rig.answer = RuntimeError("no such file: /Users/someone/bin/claude")
    await rig.monitor.tick()
    assert rig.monitor.state()["kind"] == "login"
    rig.now += 10 * MIN
    rig.answer = ("rate_limit", "You've hit your limit")
    await rig.monitor.tick()
    assert rig.monitor.state() is None


async def test_a_failed_send_is_retried_until_delivered(rig: Rig) -> None:
    rig.phone.ok = False
    rig.monitor.failed("login", LOGIN_TEXT)
    await rig.monitor.tick()
    await rig.monitor.tick()
    assert rig.phone.calls == 2 and rig.phone.sent == []
    rig.phone.ok = True
    await rig.monitor.tick()
    await rig.monitor.tick()
    assert len(rig.phone.sent) == 1


async def test_an_outage_over_before_it_was_announced_says_nothing(rig: Rig) -> None:
    rig.phone.ok = False
    rig.monitor.failed("login", LOGIN_TEXT)
    await rig.monitor.tick()
    rig.monitor.succeeded()
    rig.phone.ok = True
    await rig.monitor.tick()
    assert rig.phone.sent == []


async def test_a_clear_still_owed_goes_out_before_the_next_start(rig: Rig) -> None:
    rig.monitor.failed("login", LOGIN_TEXT)
    await rig.monitor.tick()
    rig.monitor.succeeded()
    rig.monitor.failed("login", LOGIN_TEXT)
    await rig.monitor.tick()
    assert ["again" in t.split(".")[0] for t in rig.phone.sent] == [False, True, False]


async def test_a_probe_already_on_its_way_cannot_reopen_an_outage_that_ended(rig: Rig) -> None:
    gate = asyncio.Event()

    async def slow():
        await gate.wait()
        return ("login", LOGIN_TEXT)

    rig.monitor.failed("login", LOGIN_TEXT)
    rig.monitor.probe = slow
    rig.now += 5 * MIN
    tick = asyncio.create_task(rig.monitor.tick())
    await asyncio.sleep(0.02)
    rig.monitor.succeeded()  # Mohit logged in and a real turn worked meanwhile
    gate.set()
    await tick
    assert rig.monitor.state() is None and len(rig.phone.sent) == 2


async def test_an_engine_outage_is_confirmed_by_a_probe_before_mohit_hears_of_it(rig: Rig) -> None:
    rig.answer = None  # Claude itself works: something about those three turns did not
    for _ in range(3):
        rig.monitor.failed("engine", "API Error: 500")
    await rig.monitor.tick()
    assert rig.monitor.state() is None and rig.phone.sent == []
    rig.answer = ("engine", "API Error: 500")
    for _ in range(3):
        rig.monitor.failed("engine", "API Error: 500")
    await rig.monitor.tick()
    assert rig.monitor.state()["next_probe_at"] == rig.now + 5 * MIN and len(rig.phone.sent) == 1


async def test_without_a_handle_it_logs_once_and_never_loops(tmp_path, caplog) -> None:
    calls = []
    notifier = Notifier(get_settings(), sender=lambda h, t: calls.append(t) or (True, ""))
    monitor = OutageMonitor(notifier, None, tmp_path / "o.sqlite")
    monitor.failed("login", LOGIN_TEXT)
    with caplog.at_level(logging.WARNING):
        for _ in range(5):
            await monitor.tick()
    assert calls == [] and sum("ONI_NOTIFY_HANDLE" in r.message for r in caplog.records) == 1
    assert monitor.state()["kind"] == "login"  # /health still says so


async def test_shutdown_during_a_send_does_not_lose_that_it_was_sent(rig: Rig) -> None:
    import threading

    entered, release = threading.Event(), threading.Event()
    quick_notify = rig.phone.notify

    def slow(text):
        entered.set()
        release.wait(5)
        return quick_notify(text)

    rig.phone.notify = slow
    rig.monitor.failed("login", LOGIN_TEXT)
    tick = asyncio.create_task(rig.monitor.tick())
    await asyncio.to_thread(entered.wait, 5)
    tick.cancel()
    await asyncio.gather(tick, return_exceptions=True)
    release.set()
    for _ in range(100):
        if rig.phone.sent:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    rig.phone.notify = quick_notify
    await rig.open().tick()
    assert len(rig.phone.sent) == 1


async def test_a_send_does_not_block_the_event_loop() -> None:
    import time

    class Slow:
        def notify(self, text):
            time.sleep(0.2)
            return "Notified Mohit."

    ticks = 0

    async def count():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    counter = asyncio.create_task(count())
    assert await tell(Slow(), "x") is True
    counter.cancel()
    assert ticks > 5


def test_messages_and_health_text_carry_no_paths() -> None:
    assert redact("Claude Code not found:\n  /Users/someone/lib/claude") == "Claude Code not found: <path>"
    assert redact("Not logged in · Please run /login") == "Not logged in · Please run /login"
    assert len(redact("x" * 900)) == 200


@pytest.mark.parametrize(("raw", "shown"), [
    ("Working directory does not exist: /Users/x/Documents/Vault/Japan Trip/Oni", "Working directory does not exist: <path>"),
    ("ENOENT: no such file, open '/Users/x/Vault/Dr Chan biopsy results.md'", "ENOENT: no such file, open '<path>'"),
    ("open '/Users/x/Vault/Priya's plan.md' failed", "open '<path>' failed"),
    ("cannot read ~/Vault/Dr Chan.md\nexit code 1", "cannot read <path> exit code 1"),
    ("bad link file:///Users/x/My Notes/a.md", "bad link <path>"),
    ("529 from https://api.example.com/v1/messages: overloaded", "529 from https://api.example.com/v1/messages: overloaded"),
])
def test_a_path_with_spaces_is_removed_whole(raw, shown) -> None:
    assert redact(raw) == shown


# ---- what a failure means ---------------------------------------------------------------------------


@pytest.mark.parametrize(("args", "kind"), [
    (("authentication_failed", None, LOGIN_TEXT), "login"),
    (("unknown", None, LOGIN_TEXT), "login"),  # only the wording
    ((None, 401, "API Error"), "login"),
    ((None, None, "Not logged in · Please run /login"), "login"),
    (("rate_limit", 429, "limit"), "rate_limit"),
    (("server_error", 529, "Overloaded"), "engine"),
    (("unknown", None, "Unable to connect to API"), "engine"),
    ((None, None, "Control request timeout: initialize"), "engine"),
    (("invalid_request", 400, "prompt is too long"), "turn"),
    ((None, None, "Reached maximum number of turns (40)", "error_max_turns"), "turn"),
])
def test_failure_kinds(args, kind) -> None:
    assert failure_kind(*args) == kind


# ---- the Claude engine reports, and only it ----------------------------------------------------------


def engine_rig(rig: Rig, script):
    threads, usage = ThreadStore(), UsageTracker()
    usage.outage = rig.monitor
    return ClaudeEngine(threads, ApprovalBroker(), usage, client_factory=factory(script)), threads, usage


async def login_failure(options, client):
    yield AssistantMessage(content=[TextBlock(text=LOGIN_TEXT)], model="<synthetic>", error="authentication_failed")
    yield result(text=LOGIN_TEXT, is_error=True)


async def crash(options, client):
    raise RuntimeError("Control request timeout: initialize")
    yield


async def fine(options, client):
    yield AssistantMessage(content=[TextBlock(text="hello")], model="m")
    yield result(text="hello")


async def run(engine, threads, **kw):
    return [e async for e in engine.run_turn(TurnRequest(threads.create("t").id, "hi", **kw))]


async def test_an_expired_login_is_named_and_its_text_is_not_something_oni_said(rig: Rig) -> None:
    engine, threads, usage = engine_rig(rig, login_failure)
    events = await run(engine, threads)
    assert [e.type for e in events] == ["turn_started", "error", "result"]
    assert events[1].data["kind"] == "login" and events[1].data["message"] == LOGIN_TEXT
    assert rig.monitor.state()["kind"] == "login" and usage.should_defer_background()


async def test_crashes_open_an_engine_outage_and_one_good_turn_closes_it(rig: Rig) -> None:
    engine, threads, _ = engine_rig(rig, crash)
    for _ in range(3):
        assert (await run(engine, threads))[-1].data["kind"] == "engine"
    assert rig.monitor.state()["kind"] == "engine"
    engine._client_factory = factory(fine)
    await run(engine, threads)
    assert rig.monitor.state() is None


async def test_turn_level_errors_and_oni_bugs_are_not_outages(rig: Rig) -> None:
    async def too_long(options, client):
        yield ResultMessage(subtype="error_max_turns", duration_ms=1, duration_api_ms=1, is_error=True, num_turns=40,
                            session_id="s", errors=["Reached maximum number of turns (40)"])

    engine, threads, _ = engine_rig(rig, too_long)
    for _ in range(4):
        events = await run(engine, threads)
        assert events[1].data["message"] == "Reached maximum number of turns (40)"
    engine, threads, _ = engine_rig(rig, fine)
    threads.set_session = lambda *a: 1 / 0  # Oni's own code fails, Claude does not
    for _ in range(4):
        assert (await run(engine, threads))[-1].data["kind"] == "engine"
    assert rig.monitor.state() is None


async def test_a_cli_that_goes_away_without_a_result_is_an_error(rig: Rig) -> None:
    async def silent(options, client):
        yield AssistantMessage(content=[TextBlock(text="let me")], model="m")

    engine, threads, _ = engine_rig(rig, silent)
    assert (await run(engine, threads))[-1].type == "error"


async def test_an_error_after_which_the_turn_went_on_does_not_fail_it(rig: Rig) -> None:
    async def recovered(options, client):
        yield AssistantMessage(content=[TextBlock(text="API Error: 529")], model="m", error="server_error")
        yield AssistantMessage(content=[TextBlock(text="hello")], model="m")
        yield result(text="hello")

    engine, threads, _ = engine_rig(rig, recovered)
    events = await run(engine, threads)
    assert [e.type for e in events] == ["turn_started", "text", "result"] and events[-1].data["is_error"] is False


async def test_a_subagents_error_does_not_fail_the_turn_or_pass_the_reply_off_as_an_error(rig: Rig) -> None:
    async def script(options, client):
        yield AssistantMessage(content=[TextBlock(text="The booking is made, ref 1234.")], model="m")
        yield AssistantMessage(content=[TextBlock(text=LOGIN_TEXT)], model="m", error="authentication_failed", parent_tool_use_id="t1")
        yield result(text="The booking is made, ref 1234.")

    engine, threads, _ = engine_rig(rig, script)
    events = await run(engine, threads)
    assert [e.type for e in events] == ["turn_started", "text", "result"] and events[-1].data["is_error"] is False
    assert rig.monitor.state() is None
    assert [m.content for m in threads.messages(threads.list()[0].id)] == ["hi", "The booking is made, ref 1234."]


async def test_a_subagents_message_does_not_hide_the_main_agents_error(rig: Rig) -> None:
    async def script(options, client):
        yield AssistantMessage(content=[TextBlock(text=LOGIN_TEXT)], model="m", error="authentication_failed")
        yield AssistantMessage(content=[TextBlock(text="found it")], model="m", parent_tool_use_id="t1")
        yield result(text="The booking is made, ref 1234.")

    engine, threads, _ = engine_rig(rig, script)
    events = await run(engine, threads)
    [error] = [e for e in events if e.type == "error"]
    assert error.data["message"] == LOGIN_TEXT and rig.monitor.state()["message"] == LOGIN_TEXT  # never Oni's own words


async def test_a_usage_limit_shows_that_the_login_works(rig: Rig) -> None:
    async def limited(options, client):
        yield AssistantMessage(content=[TextBlock(text="You've hit your limit")], model="m", error="rate_limit")
        yield result(text="You've hit your limit", is_error=True)

    engine, threads, _ = engine_rig(rig, limited)
    rig.monitor.failed("login", LOGIN_TEXT)
    await run(engine, threads)
    assert rig.monitor.state() is None


async def test_a_turn_mohit_stopped_is_neither_a_failure_nor_a_success(rig: Rig) -> None:
    async def interrupted(options, client):
        await engine.stop(engine_thread[0])
        raise RuntimeError("process killed")
        yield

    engine, threads, _ = engine_rig(rig, interrupted)
    engine_thread = [threads.create("t").id]
    for _ in range(4):
        events = [e async for e in engine.run_turn(TurnRequest(engine_thread[0], "hi"))]
        assert events[-1].data["kind"] == "cancelled"
    assert rig.monitor.state() is None
    rig.monitor.failed("login", LOGIN_TEXT)
    async for _ in engine.run_turn(TurnRequest(engine_thread[0], "hi")):
        pass
    assert rig.monitor.state() is not None


async def test_codex_answering_does_not_end_claudes_outage(rig: Rig) -> None:
    class Codex:
        name = "codex"

        async def run_turn(self, request):
            yield Event("result", {"text": "from codex", "is_error": False})

        async def stop(self, t):
            return False

    engine, threads, usage = engine_rig(rig, fine)
    usage.update({"status": "rejected", "resetsAt": 9_999_999_999})
    rig.monitor.failed("login", LOGIN_TEXT)
    events = await run(FailoverEngine(engine, Codex(), usage), threads)
    assert events[-1].data["text"] == "from codex" and rig.monitor.state()["kind"] == "login"


async def test_an_expired_login_goes_to_codex_and_mohit_is_told_who_answers(rig: Rig) -> None:
    engine, threads, usage = engine_rig(rig, login_failure)
    codex = Codex(threads=threads, usage=usage)
    rig.monitor.stand_in = usage.codex_answers
    events = await run(FailoverEngine(engine, codex.engine, usage), threads)
    assert not [e for e in events if e.type == "error"] and events[-1].data["text"] == "hello"
    assert next(e.data for e in events if e.type == "engine_switch")["reason"] == "login expired"
    assert rig.monitor.state()["kind"] == "login"  # handed over, not hidden
    await rig.monitor.tick()
    assert "Codex is answering meanwhile" in rig.phone.sent[0] and "claude auth login" in rig.phone.sent[0]


async def test_the_message_promises_nothing_codex_cannot_do(rig: Rig) -> None:
    usage = UsageTracker()
    usage.outage, usage.stand_in, rig.monitor.stand_in = rig.monitor, True, usage.codex_answers
    usage.codex.failed()
    rig.monitor.failed("login", LOGIN_TEXT)
    await rig.monitor.tick()
    assert "Codex" not in rig.phone.sent[0] and "paused" in rig.phone.sent[0]


async def test_a_waiting_mohit_brings_the_check_of_claudes_login_forward(rig: Rig) -> None:
    engine, threads, usage = engine_rig(rig, fine)
    for _ in range(3):  # the check has backed off
        rig.monitor.failed("login", LOGIN_TEXT)
        rig.now += 60 * MIN
        await rig.monitor.tick()
    failover = FailoverEngine(engine, Codex(threads=threads, usage=usage).engine, usage)
    await run(failover, threads)
    assert rig.monitor.state()["next_probe_at"] <= rig.now + MIN
    rig.answer, rig.now = None, rig.now + MIN
    await rig.monitor.tick()
    events = await run(failover, threads)  # it works again, so the next message is Claude's
    assert events[0].type == "turn_started" and events[0].data["engine"] == "claude"


# ---- background jobs --------------------------------------------------------------------------------


async def job(rig: Rig, script, **kw):
    engine, threads, usage = engine_rig(rig, script)
    r = await run_job(threads, TurnManager(engine), usage, kind="sweep", title="x", prompt="p", **kw)
    return r, threads


async def test_a_job_the_outage_broke_is_deferred_and_the_next_one_never_starts(rig: Rig) -> None:
    r, _ = await job(rig, login_failure)
    assert r.status == "deferred" and r.error == LOGIN_TEXT
    r, threads = await job(rig, fine)
    assert r.status == "deferred" and len(threads.list()) == 1  # only the first job's Thread
    r, _ = await job(rig, fine, force=True)  # Mohit pressed the button
    assert r.status == "done" and rig.monitor.state() is None


async def test_a_job_that_had_already_used_a_tool_is_not_run_again(rig: Rig) -> None:
    async def expires_midway(options, client):
        yield AssistantMessage(content=[ToolUseBlock(id="1", name="Bash", input={"command": "ls"})], model="m")
        async for msg in login_failure(options, client):
            yield msg

    r, _ = await job(rig, expires_midway)
    assert r.status == "error" and rig.monitor.state()["kind"] == "login"


async def test_a_single_crash_is_a_failed_job_not_an_outage(rig: Rig) -> None:
    r, _ = await job(rig, crash)
    assert r.status == "error"


# ---- quick calls ------------------------------------------------------------------------------------


def fake_query(*messages, then: Exception | None = None):
    async def query(prompt, options):
        for m in messages:
            yield m
        if then:
            raise then
    return query


async def test_a_quick_call_starts_quickly_and_on_the_subscription(monkeypatch) -> None:
    seen = []

    async def query(prompt, options):
        seen.append(options.env)
        yield result(text="fine")

    monkeypatch.setattr(quick, "query", query)
    assert await quick.ask("s", "p") == "fine"
    assert seen[0]["DISABLE_TELEMETRY"] == "1" and seen[0]["ANTHROPIC_API_KEY"] == ""


async def test_a_quick_call_never_passes_an_error_off_as_an_answer(monkeypatch) -> None:
    bad = AssistantMessage(content=[TextBlock(text=LOGIN_TEXT)], model="m", error="authentication_failed")
    monkeypatch.setattr(quick, "query", fake_query(bad, result(text=LOGIN_TEXT, is_error=True), then=RuntimeError("exit 1")))
    assert await quick.ask("s", "p") == ""
    assert await quick.probe() == ("login", LOGIN_TEXT)
    monkeypatch.setattr(quick, "query", fake_query(then=RuntimeError("spawn failed")))
    assert await quick.ask("s", "p") == ""
    assert await quick.probe() == ("engine", "spawn failed")
    monkeypatch.setattr(quick, "query", fake_query(AssistantMessage(content=[TextBlock(text="ok")], model="m"), result(text="ok")))
    assert await quick.ask("s", "p") == "ok" and await quick.probe() is None


async def test_a_probe_that_hangs_is_a_failure(monkeypatch) -> None:
    async def query(prompt, options):
        await asyncio.sleep(60)
        yield

    monkeypatch.setattr(quick, "query", query)
    monkeypatch.setattr(quick, "PROBE_TIMEOUT_S", 0.05)
    assert (await quick.probe())[0] == "engine"

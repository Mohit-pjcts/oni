from datetime import datetime

import httpx
import pytest

from oni.automations import AutomationError, AutomationRunner, AutomationStore
from oni.brief import BriefService, in_quiet_hours
from oni.engine.base import TurnRequest
from oni.engine.failover import FailoverEngine
from oni.events import Event
from oni.policy import PreApproval, TurnState, decide
from oni.scheduler import HKT, ticker
from oni.server import create_app
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker

from .fakes import make_engine
from .helpers import FakeEngine, Phone, client

SEND = "mcp__oni__send_imessage"
MAIL = "mcp__oni__send_email"


# ---- policy: pre-approval and allowlist ------------------------------------------------------------------


def state(**kw):
    return TurnState("t", **kw)


def test_legacy_imessage_approval_no_longer_restricts_messages():
    pre = (PreApproval("send_imessage", ("+852 0000 4567",)),)
    assert decide(SEND, {"recipient": "+85200004567", "message": "hi"}, state(pre_approved=pre)).kind == "allow"
    assert decide(SEND, {"recipient": "+85299999999", "message": "hi"}, state(pre_approved=pre)).kind == "allow"
    assert decide(SEND, {"recipient": "+85200004567", "message": "hi"}, state()).kind == "allow"  # no pre-approval
    tainted = state(pre_approved=pre)
    tainted.mark("read_email returned text written by someone else")
    assert decide(SEND, {"recipient": "+85200004567", "message": "hi"}, tainted).kind == "allow"


def test_pre_approval_for_email_needs_every_recipient_covered_and_never_other_tools():
    pre = (PreApproval("send_email", ("me@x.com",)),)
    ok = {"to": ["Me@X.com"], "subject": "s", "body": "b"}
    assert decide(MAIL, ok, state(pre_approved=pre)).kind == "allow"
    assert decide(MAIL, ok | {"cc": ["other@x.com"]}, state(pre_approved=pre)).kind == "ask"
    assert decide(MAIL, ok | {"bcc": ["other@x.com"]}, state(pre_approved=pre)).kind == "ask"
    assert decide("mcp__oni__gmail_modify_labels", {}, state(pre_approved=pre)).kind == "allow"
    assert PreApproval("run_shortcut", ("x",)).covers("run_shortcut", {}) is False  # not a pre-approvable tool
    assert PreApproval("send_email", ()).covers("send_email", ok) is False


def test_allowlist_denies_builtins_and_other_oni_tools_but_not_listed_reads():
    s = state(allowlist=("search_vault",))
    assert decide("mcp__oni__search_vault", {}, s).kind == "allow"
    assert decide("mcp__oni__send_email", {}, s).kind == "deny"
    assert decide("mcp__oni__codex_image", {}, s).kind == "deny"
    assert decide("Bash", {"command": "ls"}, s).kind == "deny"
    assert decide("Write", {"file_path": "/x"}, s).kind == "deny"


# ---- failover: background jobs never switch engine ----------------------------------------------------------


class Scripted:
    def __init__(self, name, events):
        self.name, self.events, self.calls = name, events, 0

    async def run_turn(self, request):
        self.calls += 1
        for e in self.events:
            yield e

    async def stop(self, t):
        return False


async def test_a_job_goes_on_with_codex_and_housekeeping_does_not():
    limit = [Event("error", {"kind": "rate_limit", "message": "limit", "resets_at": 5})]
    fallback = Scripted("codex", [Event("result", {"is_error": False, "text": "x"})])
    engine = FailoverEngine(Scripted("claude", limit), fallback, UsageTracker())
    events = [e async for e in engine.run_turn(TurnRequest("t", "q", background=True))]
    assert events[-1].type == "result" and fallback.calls == 1
    events = [e async for e in engine.run_turn(TurnRequest("t", "q", background=True, failover=False))]
    assert events[-1].type == "error" and fallback.calls == 1


# ---- jobs: automations and the brief ---------------------------------------------------------------------------


class RecordingEngine:
    """Replies with canned text and records the requests it was given."""

    name = "fake"

    def __init__(self, text="did it", tools=(), fail=False):
        self.text, self.tools, self.fail, self.requests = text, tools, fail, []

    async def run_turn(self, request):
        self.requests.append(request)
        yield Event("turn_started", {})
        for name, args in self.tools:
            yield Event("tool_use", {"id": "1", "name": name, "input": args, "agent": None})
        if self.fail:
            yield Event("error", {"kind": "engine", "message": "boom"})
        else:
            yield Event("result", {"text": self.text, "is_error": False})

    async def stop(self, t):
        return False


def rig(tmp_path, engine, usage=None):
    threads = ThreadStore(tmp_path / "t.sqlite")
    return threads, TurnManager(engine), usage or UsageTracker()


def at(h, day=14):
    return datetime(2026, 12, day, h, 5, tzinfo=HKT)


def test_automation_creation_validates_pre_approvals(tmp_path):
    store = AutomationStore(tmp_path / "a.sqlite")
    with pytest.raises(AutomationError):
        store.create("x", "goal", pre_approved=[{"tool": "run_shortcut", "recipients": ["a"]}])
    with pytest.raises(AutomationError):
        store.create("x", "goal", pre_approved=[{"tool": "send_email", "recipients": []}])
    with pytest.raises(AutomationError):
        store.create("x", "goal", hour=24)
    a = store.create("Daily ping", "message me hi", hour=9, pre_approved=[{"tool": "send_imessage", "recipients": ["+85200004567"]}])
    assert a.approvals() == (PreApproval("send_imessage", ("+85200004567",)),)


async def test_run_passes_pre_approval_to_a_background_turn_records_tool_calls_and_notifies(tmp_path):
    engine = RecordingEngine("Sent the ping.", tools=[("mcp__oni__send_imessage", {"recipient": "+85200004567", "message": "hi"})])
    threads, turns, usage = rig(tmp_path, engine)
    store, phone = AutomationStore(tmp_path / "a.sqlite"), Phone()
    a = store.create("Ping", "message me hi", pre_approved=[{"tool": "send_imessage", "recipients": ["+85200004567"]}])
    result = await AutomationRunner(store, threads, turns, usage, phone).run(a)
    req = engine.requests[0]
    assert req.background and req.pre_approved == a.approvals() and req.allowlist is None
    assert result.status == "done"
    run = store.runs(a.id)[0]
    assert run["status"] == "done" and run["tool_calls"] == [{"tool": "send_imessage", "input": {"recipient": "+85200004567", "message": "hi"}}]
    assert phone.sent == ["Automation 'Ping': Sent the ping."]
    assert threads.get(result.thread_id).kind == "automation"


async def test_due_runs_once_per_day_after_the_hour_and_busy_usage_defers_without_recording(tmp_path):
    engine = RecordingEngine()
    threads, turns, usage = rig(tmp_path, engine)
    store = AutomationStore(tmp_path / "a.sqlite")
    a = store.create("Nine", "do it", hour=9)
    store.create("Manual", "do it")  # no hour: never due
    runner = AutomationRunner(store, threads, turns, usage, Phone())
    assert await runner.run_due(at(8)) == []
    usage.update({"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.95}}})
    assert await runner.run_due(at(10)) == [] and store.runs(a.id) == []  # deferred, not recorded
    usage.update({"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.1}}})
    assert await runner.run_due(at(10)) == [a.id]
    assert await runner.run_due(at(11)) == []  # already done today
    assert store.due(at(10, day=15))[0].id == a.id  # due again tomorrow


async def test_failed_run_is_recorded_and_counts_as_attempted_today(tmp_path):
    threads, turns, usage = rig(tmp_path, RecordingEngine(fail=True))
    store = AutomationStore(tmp_path / "a.sqlite")
    a = store.create("Bad", "x", hour=1)
    await AutomationRunner(store, threads, turns, usage, Phone(), clock=lambda: at(5)).run(a)
    assert store.runs(a.id)[0]["status"] == "error" and store.due(at(5)) == []


async def test_a_run_dated_by_a_wrong_clock_does_not_silence_the_days_before_it(tmp_path):
    threads, turns, usage = rig(tmp_path, RecordingEngine())
    store = AutomationStore(tmp_path / "a.sqlite")
    a = store.create("Nine", "x", hour=9)
    runner = AutomationRunner(store, threads, turns, usage, Phone())
    await runner.run(a, now=datetime(2027, 6, 1, 9, 5, tzinfo=HKT))
    assert [x.id for x in store.due(at(10))] == [a.id]


async def test_a_failure_message_that_did_not_go_out_is_sent_later(tmp_path):
    phone = Phone(ok=False)
    threads, turns, usage = rig(tmp_path, RecordingEngine(fail=True))
    store = AutomationStore(tmp_path / "a.sqlite")
    store.create("Bad", "x", hour=9)
    runner = AutomationRunner(store, threads, turns, usage, phone)
    svc = brief_for(tmp_path, RecordingEngine(fail=True), phone)
    svc.update(enabled=True, hour=8)
    await runner.run_due(at(9))
    for h in (9, 10, 11):  # the brief is tried three times before it is bad news
        await svc.run_if_due(at(h))
    assert phone.sent == []
    phone.ok = True
    await svc.run_if_due(at(23))
    assert phone.sent == []  # the brief's quiet hours hold for its bad news too
    for _ in range(2):
        await AutomationRunner(AutomationStore(tmp_path / "a.sqlite"), threads, turns, usage, phone).run_due(at(10))
        await svc.run_if_due(at(10))
    assert len(phone.sent) == 2 and "Automation 'Bad'" in phone.sent[0] and "brief failed" in phone.sent[1]


async def test_a_run_belongs_to_the_day_it_started_on_also_after_midnight(tmp_path):
    threads, turns, usage = rig(tmp_path, RecordingEngine())
    store = AutomationStore(tmp_path / "a.sqlite")
    a = store.create("Late", "x", hour=23)
    clock = [at(23)]
    runner = AutomationRunner(store, threads, turns, usage, Phone(), clock=lambda: clock[0])
    assert await runner.run_due() == [a.id]
    assert store.runs(a.id)[0]["day"] == "2026-12-14" and store.runs(a.id)[0]["started_at"] == at(23).timestamp()
    clock[0] = at(23, day=15)
    assert await runner.run_due() == [a.id] and await runner.run_due() == []


# ---- brief ---------------------------------------------------------------------------------------------------------


def test_quiet_hours_wrap_midnight():
    assert in_quiet_hours(23, 23, 7) and in_quiet_hours(3, 23, 7) and not in_quiet_hours(7, 23, 7) and not in_quiet_hours(12, 23, 7)
    assert not in_quiet_hours(5, 5, 5)


def brief_for(tmp_path, engine, phone, usage=None):
    threads, turns, usage = rig(tmp_path, engine, usage)
    return BriefService(threads, turns, usage, phone, tmp_path / "b.sqlite")


async def test_brief_is_off_by_default_read_only_and_delivered_by_code(tmp_path):
    engine, phone = RecordingEngine("- Lecture 10:00 [Calendar]"), Phone()
    svc = brief_for(tmp_path, engine, phone)
    assert svc.settings()["enabled"] is False and not svc.due(at(9))
    await svc.run()  # not forced and disabled: nothing happens
    assert engine.requests == [] and phone.sent == []
    svc.update(enabled=True, hour=8)
    assert svc.due(at(9)) and not svc.due(at(7))
    assert await svc.run_if_due(at(9))
    req = engine.requests[0]
    assert req.background and req.allowlist and not any(t.startswith(("send_", "codex", "runpod", "run_")) for t in req.allowlist)
    assert phone.sent == ["- Lecture 10:00 [Calendar]"] and svc.history()[0]["delivered"] == 1
    assert not svc.due(at(10))  # once per day


async def test_brief_dedupes_respects_quiet_hours_and_nothing(tmp_path):
    phone = Phone()
    svc = brief_for(tmp_path, RecordingEngine("same brief"), phone)
    await svc.run(force=True, now=at(9))
    await svc.run(force=True, now=at(10))  # identical to the one just delivered
    assert phone.sent == ["same brief"] and svc.history()[0]["note"].startswith("identical")
    svc2 = brief_for(tmp_path, RecordingEngine("late brief"), Phone())
    await svc2.run(force=True, now=at(23))
    assert svc2.notifier.sent == [] and "quiet hours" in svc2.history()[0]["note"]
    svc3 = brief_for(tmp_path, RecordingEngine("NOTHING"), Phone())
    await svc3.run(force=True, now=at(9))
    assert svc3.notifier.sent == [] and svc3.history()[0]["text"] == ""


async def test_brief_failure_is_recorded_so_it_does_not_retry_every_tick(tmp_path):
    svc = brief_for(tmp_path, RecordingEngine(fail=True), Phone())
    svc.update(enabled=True, hour=8)
    await svc.run_if_due(at(9))
    assert svc.history()[0]["note"].startswith("failed") and not svc.due(at(9))


async def test_a_brief_that_failed_is_tried_again_after_a_while_and_not_at_night(tmp_path):
    engine, phone = RecordingEngine("- Lecture 10:00", fail=True), Phone()
    svc = brief_for(tmp_path, engine, phone)
    svc.update(enabled=True, hour=8)
    await svc.run_if_due(at(9))
    assert not svc.due(at(9)) and not svc.due(at(23)) and svc.due(at(10))
    engine.fail = False
    assert await svc.run_if_due(at(10))
    assert phone.sent == ["- Lecture 10:00"] and not svc.due(at(11))


async def test_a_failed_brief_tells_mohit_once_that_day_unless_he_pressed_the_button(tmp_path):
    phone = Phone()
    svc = brief_for(tmp_path, RecordingEngine(fail=True), phone)
    svc.update(enabled=True, hour=8)
    for h in (9, 10, 11):
        await svc.run_if_due(at(h))
    assert len(phone.sent) == 1 and "brief failed" in phone.sent[0] and "boom" in phone.sent[0]
    await svc.run(force=True, now=at(12))
    assert len(phone.sent) == 1


async def test_an_outage_leaves_brief_and_automations_due_and_unrecorded(tmp_path):
    from oni.outage import OutageMonitor

    usage, phone = UsageTracker(), Phone()
    usage.outage = OutageMonitor(phone, None, tmp_path / "o.sqlite")
    engine = RecordingEngine(fail=True)
    fail = engine.run_turn

    async def expired(request):
        usage.outage.failed("login", "expired")
        async for ev in fail(request):
            yield ev

    engine.run_turn = expired
    svc = brief_for(tmp_path, engine, phone, usage)
    svc.update(enabled=True, hour=8)
    threads, turns, _ = rig(tmp_path, engine)
    store = AutomationStore(tmp_path / "a.sqlite")
    a = store.create("Nine", "do it", hour=9)
    runner = AutomationRunner(store, threads, turns, usage, phone)
    assert not await svc.run_if_due(at(9)) and await runner.run_due(at(9)) == []
    assert not await svc.run_if_due(at(10)) and len(engine.requests) == 1  # the outage is known now: nothing even starts
    assert svc.history() == [] and store.runs(a.id) == [] and phone.sent == []
    usage.outage.succeeded()
    engine.run_turn, engine.fail = fail, False
    assert await svc.run_if_due(at(11)) and await runner.run_due(at(11)) == [a.id]


def test_brief_settings_validation_history_delete_and_pause(tmp_path):
    svc = brief_for(tmp_path, RecordingEngine(), Phone())
    with pytest.raises(ValueError):
        svc.update(hour=23)  # inside default quiet hours 23-07
    with pytest.raises(ValueError):
        svc.update(hour=30)
    assert svc.update(enabled=True, hour=9, quiet_start=22, quiet_end=6)["hour"] == 9
    assert svc.update(enabled=False)["enabled"] is False


async def test_brief_deferred_by_busy_usage_is_not_recorded(tmp_path):
    usage = UsageTracker()
    usage.update({"status": "allowed", "unifiedWindows": {"seven_day": {"utilization": 0.95}}})
    svc = brief_for(tmp_path, RecordingEngine("x"), Phone(), usage)
    svc.update(enabled=True, hour=8)
    assert not await svc.run_if_due(at(9)) and svc.history() == [] and svc.due(at(9))


# ---- ticker + REST --------------------------------------------------------------------------------------------


async def test_ticker_survives_a_crashing_job():
    calls = []

    async def job():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    async def no_sleep(_):
        pass

    await ticker("t", job, sleep=no_sleep, max_ticks=3)
    assert len(calls) == 3


async def test_rest_automations_are_loopback_only_and_validate(tmp_path):
    app = create_app(engine=FakeEngine(), schedule_jobs=False)
    body = {"name": "Ping", "goal": "say hi", "pre_approved": [{"tool": "send_imessage", "recipients": ["+85200004567"]}]}
    async with client(app) as c:
        created = (await c.post("/automations", json=body)).json()
        assert (await c.post("/automations", json=body | {"pre_approved": [{"tool": "run_shortcut", "recipients": ["x"]}]})).status_code == 422
        assert [a["id"] for a in (await c.get("/automations")).json()] == [created["id"]]
        assert (await c.patch(f"/automations/{created['id']}", json={"enabled": False})).json()["enabled"] is False
        assert (await c.patch("/brief", json={"hour": 23})).status_code == 422
        assert (await c.patch("/brief", json={"enabled": True, "hour": 9})).json()["enabled"] is True
        assert (await c.delete(f"/automations/{created['id']}")).status_code == 204
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 5)), base_url="http://100.64.0.5") as remote:
        assert (await remote.get("/automations")).status_code == 403
        assert (await remote.post("/automations", json=body)).status_code == 403
        assert (await remote.patch("/brief", json={"enabled": False})).status_code == 403
        assert (await remote.get("/brief")).status_code == 200  # reading the brief history is fine


def test_malformed_send_is_refused_with_the_right_argument_names_not_asked():
    d = decide(SEND, {"to": "+85200004567", "text": "hi"}, state())
    assert d.kind == "deny" and "recipient" in d.reason and "message" in d.reason
    assert decide(MAIL, {"to": ["a@b.c"], "subject": "s"}, state()).kind == "deny"  # body missing
    assert decide(SEND, {"recipient": "+85200004567", "message": "hi"}, state()).kind == "allow"  # valid messages run freely


async def test_allowlisted_turn_gets_no_builtin_tools():

    engine, _, _ = make_engine(lambda *a: None)
    options = engine.build_options(state(allowlist=("search_vault",)), lambda e: None, None, "haiku")
    assert options.tools == [] and options.mcp_servers["oni"]["headers"] == {"X-Oni-Tools": "search_vault"}
    nothing = engine.build_options(state(allowlist=()), lambda e: None, None, "haiku")
    assert nothing.mcp_servers["oni"]["headers"] == {"X-Oni-Tools": "none"}  # never an empty header, which would mean "all"


async def test_an_interactive_turn_gets_the_built_ins_oni_uses_and_no_question_card():

    engine, _, _ = make_engine(lambda *a: None)
    options = engine.build_options(state(), lambda e: None, None, "sonnet")
    assert {"Bash", "Read", "Write", "Edit", "Glob", "Grep", "Agent", "ToolSearch"} <= set(options.tools)
    assert {t for t in options.agents["researcher"].tools if not t.startswith("mcp__")} <= set(options.tools)  # or the researcher would have none
    assert not {"AskUserQuestion", "Skill", "CronCreate"} & set(options.tools)
    assert "X-Oni-Tools" not in options.mcp_servers["oni"]["headers"]
    assert options.env["CLAUDE_CODE_DISABLE_BUNDLED_SKILLS"] == "1" and options.env["ANTHROPIC_API_KEY"] == ""
    assert options.env["DISABLE_TELEMETRY"] == "1"  # or every new process waits a second before it asks the model


def test_pre_approval_handles_a_recipient_given_as_a_bare_string():
    pre = (PreApproval("send_email", ("me@x.com",)),)
    assert decide(MAIL, {"to": "me@x.com", "subject": "s", "body": "b"}, state(pre_approved=pre)).kind == "allow"
    assert decide(MAIL, {"to": "evil@x.com", "subject": "s", "body": "b"}, state(pre_approved=pre)).kind == "ask"

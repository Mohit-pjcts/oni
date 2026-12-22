import asyncio
import sqlite3
from datetime import datetime, timedelta

import pytest

from oni.events import Acts
from oni.outage import OutageMonitor
from oni.scheduled_tasks import (
    CUT_OFF,
    GRACE_SECONDS,
    TaskError,
    TaskRunner,
    TaskStore,
    framed,
    next_after,
    parse_when,
)
from oni.scheduler import HKT
from oni.stream import Outcome
from oni.tools.server import build_server

from .test_tools import call, make_ctx

NOW = datetime(2026, 12, 15, 0, 59, 0, tzinfo=HKT)


class FakeStream:
    """Takes a message; the test ends its turn with :meth:`end`, or ``outcome`` ends every one at once."""

    def __init__(self, fail=False, outcome=None):
        self.calls, self.fail, self.outcome, self.finished = [], fail, outcome, []

    async def submit(self, text, channel="dashboard", pinned=None, prompt=None, finished=None, **kw):
        if self.fail:
            raise KeyError(pinned)
        self.calls.append({"text": text, "channel": channel, "pinned": pinned, "prompt": prompt})
        self.finished.append(finished)
        if self.outcome:
            finished.set_result(self.outcome)
        return {}

    async def end(self, status, reason="", tools=()):
        self.finished[-1].set_result(Outcome(status, reason, Acts(list(tools))))
        await settled()


async def settled():
    for _ in range(10):
        await asyncio.sleep(0.01)  # the follower also sends in a worker thread


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def notify(self, text):
        self.sent.append(text)


def runner(tmp_path, stream=None, **kw):
    store = TaskStore(tmp_path / "t.sqlite")
    return store, TaskRunner(store, stream or FakeStream(outcome=Outcome("done")), FakeNotifier(), **kw)


async def fire(tmp_path, repeat="", **kw):
    """One task, started: (stream, store, runner, task)."""
    stream = FakeStream()
    store, r = runner(tmp_path, stream, **kw)
    task = store.add("message Priya the plan", NOW + timedelta(minutes=1), repeat=repeat, now=NOW.timestamp())
    assert await r.run_due(NOW + timedelta(minutes=1, seconds=5)) == [task.id]
    return stream, store, r, task


def test_parse_when_clock_time_rolls_to_tomorrow_and_minutes_and_iso():
    assert parse_when("01:00", now=NOW) == NOW.replace(hour=1, minute=0)
    assert parse_when("00:30", now=NOW) == NOW.replace(hour=0, minute=30) + timedelta(days=1)
    assert parse_when(in_minutes=5, now=NOW) == NOW + timedelta(minutes=5)
    assert parse_when("2026-12-16T08:15", now=NOW) == datetime(2026, 12, 16, 8, 15, tzinfo=HKT)
    for bad in ("", "soon", "25:99"):
        with pytest.raises(TaskError):
            parse_when(bad, now=NOW)
    with pytest.raises(TaskError):
        parse_when(in_minutes=0, now=NOW)


def test_add_rejects_past_empty_and_bad_repeat(tmp_path):
    s = TaskStore(tmp_path / "t.sqlite")
    with pytest.raises(TaskError, match="past"):
        s.add("x", NOW - timedelta(minutes=1), now=NOW.timestamp())
    with pytest.raises(TaskError, match="prompt"):
        s.add("  ", NOW + timedelta(hours=1), now=NOW.timestamp())
    with pytest.raises(TaskError, match="repeat"):
        s.add("x", NOW + timedelta(hours=1), repeat="monthly", now=NOW.timestamp())


def test_next_after_keeps_clock_time_and_skips_weekends():
    fri = datetime(2026, 12, 18, 8, 0, tzinfo=HKT).timestamp()  # a Friday
    assert datetime.fromtimestamp(next_after(fri, "weekdays", fri), HKT).strftime("%a %H:%M") == "Mon 08:00"
    assert datetime.fromtimestamp(next_after(fri, "daily", fri), HKT).strftime("%a %H:%M") == "Sat 08:00"
    assert datetime.fromtimestamp(next_after(fri, "weekly", fri), HKT).day == 25
    assert next_after(fri, "", fri) is None
    stale = datetime(2026, 12, 1, 8, 0, tzinfo=HKT).timestamp()  # long overdue: lands in the future, not the past
    assert next_after(stale, "daily", fri) > fri


async def test_due_task_is_submitted_once_pinned_to_its_space_with_a_framed_prompt(tmp_path):
    stream = FakeStream()
    store, r = runner(tmp_path, stream)
    task = store.add("WhatsApp-call Tobias", NOW + timedelta(minutes=1), space="Internships", now=NOW.timestamp())
    assert await r.run_due(NOW) == []  # not yet
    due = NOW + timedelta(minutes=1, seconds=5)
    assert await r.run_due(due) == [task.id]
    assert await r.run_due(due) == []  # claimed: never fires twice
    (call_,) = stream.calls
    assert call_["channel"] == "scheduled" and call_["pinned"] == "Internships" and call_["text"].startswith("⏰")
    assert "do it now" in call_["prompt"] and "WhatsApp-call Tobias" in call_["prompt"]
    assert store.get(task.id).status == "running" and store.pending() == []
    await stream.end("done")
    assert store.get(task.id).status == "done" and r.notifier.sent == []


async def test_repeating_task_is_rearmed_for_the_next_slot(tmp_path):
    store, r = runner(tmp_path)
    task = store.add("check inbox", NOW + timedelta(minutes=1), repeat="daily", now=NOW.timestamp())
    await r.run_due(NOW + timedelta(minutes=1, seconds=1))
    await settled()
    again = store.get(task.id)
    assert again.status == "pending" and again.run_at == task.run_at + 86400


async def test_a_task_too_late_is_missed_and_reported_not_run(tmp_path):
    stream = FakeStream()
    store, r = runner(tmp_path, stream)
    task = store.add("call him", NOW + timedelta(minutes=1), now=NOW.timestamp())
    assert await r.run_due(NOW + timedelta(minutes=1, seconds=GRACE_SECONDS + 5)) == []
    assert stream.calls == [] and store.get(task.id).status == "missed"
    assert "Missed scheduled task" in r.notifier.sent[0]


async def test_a_submit_failure_is_recorded_and_never_crashes_the_ticker(tmp_path):
    store, r = runner(tmp_path, FakeStream(fail=True))
    task = store.add("x", NOW + timedelta(minutes=1), space="Gone", now=NOW.timestamp())
    assert await r.run_due(NOW + timedelta(minutes=1, seconds=1)) == []
    got = store.get(task.id)
    assert got.status == "failed" and "could not start" in got.note and len(r.notifier.sent) == 1


async def test_a_failed_turn_is_failed_with_the_reason_and_told_once(tmp_path):
    stream, store, r, task = await fire(tmp_path)
    await stream.end("failed", "Failed to authenticate", ["mcp__oni__send_imessage"])
    got = store.get(task.id)
    assert got.status == "failed" and "Failed to authenticate" in got.note and "send_imessage" in got.note
    await r.run_due(NOW + timedelta(minutes=5))
    assert len(r.notifier.sent) == 1 and "failed" in r.notifier.sent[0] and "Failed to authenticate" in r.notifier.sent[0]


@pytest.mark.parametrize(("ended", "note"), [("stopped", "stopped"), ("cancelled", "queue")])
async def test_what_mohit_ended_himself_is_recorded_without_a_message(tmp_path, ended, note):
    stream, store, r, task = await fire(tmp_path)
    await stream.end(ended)
    await r.run_due(NOW + timedelta(minutes=5))
    assert store.get(task.id).status == "cancelled" and note in store.get(task.id).note and r.notifier.sent == []


async def test_a_repeating_task_rearms_after_the_run_and_keeps_the_last_outcome(tmp_path):
    now = [0.0]
    stream, store, r, task = await fire(tmp_path, repeat="daily", clock=lambda: now[0])
    assert store.get(task.id).status == "running"
    now[0] += 25 * 3600  # it waited for a click for more than a day: the next run is the one after that
    await stream.end("failed", "boom")
    got = store.get(task.id)
    assert (got.status, got.last_status, got.note) == ("pending", "failed", "boom") and got.run_at == task.run_at + 2 * 86400
    assert len(r.notifier.sent) == 1


async def test_a_repeating_task_can_be_cancelled_while_it_runs(tmp_path):
    stream, store, _, task = await fire(tmp_path, repeat="daily")
    assert TaskStore(tmp_path / "t.sqlite").cancel(task.id).repeat == ""  # from oni-tools, maybe by the task's own turn
    await stream.end("done")
    assert store.get(task.id).status == "done" and store.pending() == []


async def test_a_failed_send_is_retried_even_after_a_restart(tmp_path):
    stream, store, r, _ = await fire(tmp_path)
    r.notifier.notify = lambda text: "Error: Messages is not running"
    await stream.end("failed", "boom")
    again = TaskRunner(TaskStore(tmp_path / "t.sqlite"), stream, FakeNotifier())
    await again.run_due(NOW + timedelta(minutes=9))
    await again.run_due(NOW + timedelta(minutes=10))
    assert len(again.notifier.sent) == 1 and store.outbox.pending() == []


async def test_restart_fails_a_running_task_tells_him_and_never_runs_it_again(tmp_path):
    _, store, r, task = await fire(tmp_path)
    daily = store.add("check inbox", NOW + timedelta(minutes=2), repeat="daily", now=NOW.timestamp())
    later = NOW + timedelta(minutes=2, seconds=5)
    await r.run_due(later)
    await r.close()
    assert {t.id for t in store.running()} == {task.id, daily.id}
    again = TaskRunner(store, FakeStream(), FakeNotifier())
    assert set(again.recover(later)) == {task.id, daily.id}
    assert store.get(task.id).status == "failed" and store.get(task.id).note == CUT_OFF
    assert store.get(daily.id).status == "pending" and store.get(daily.id).last_status == "failed"
    assert await again.run_due(later) == [] and again.stream.calls == []
    assert len(again.notifier.sent) == 2 and again.recover(later) == []


def outage_on(tmp_path, clock):
    m = OutageMonitor(FakeNotifier(), None, tmp_path / "o.sqlite", clock=clock)
    m.failed("login", "expired")
    return m


async def test_a_due_task_waits_out_an_outage_within_the_grace_period(tmp_path):
    outage = outage_on(tmp_path, NOW.timestamp)
    stream = FakeStream(outcome=Outcome("done"))
    store, r = runner(tmp_path, stream, outage=outage)
    task = store.add("x", NOW + timedelta(minutes=1), now=NOW.timestamp())
    assert await r.run_due(NOW + timedelta(minutes=3)) == [] and stream.calls == []
    assert store.get(task.id).status == "pending" and "login" in store.get(task.id).held
    outage.succeeded()
    assert await r.run_due(NOW + timedelta(minutes=8)) == [task.id]
    await settled()
    assert store.get(task.id).status == "done" and store.get(task.id).held is None and r.notifier.sent == []


async def test_a_due_task_is_not_held_while_codex_answers(tmp_path):
    stream = FakeStream(outcome=Outcome("done"))
    store, r = runner(tmp_path, stream, outage=outage_on(tmp_path, NOW.timestamp), stand_in=lambda: True)
    task = store.add("x", NOW + timedelta(minutes=1), now=NOW.timestamp())
    assert await r.run_due(NOW + timedelta(minutes=3)) == [task.id]
    await settled()
    assert store.get(task.id).status == "done" and store.get(task.id).held is None


@pytest.mark.parametrize("cleared", [False, True])
async def test_an_outage_longer_than_the_grace_period_makes_it_missed_with_that_reason(tmp_path, cleared):
    outage = outage_on(tmp_path, NOW.timestamp)
    stream = FakeStream()
    store, r = runner(tmp_path, stream, outage=outage)
    task = store.add("x", NOW + timedelta(minutes=1), now=NOW.timestamp())
    await r.run_due(NOW + timedelta(minutes=10))
    if cleared:  # just before the tick that finds it too late
        outage.succeeded()
    assert await r.run_due(NOW + timedelta(minutes=12)) == [] and stream.calls == []
    got = store.get(task.id)
    assert got.status == "missed" and "login" in got.note and "not running" not in got.note
    assert len(r.notifier.sent) == 1 and "login" in r.notifier.sent[0]


def test_only_one_of_two_processes_claims_a_task(tmp_path):
    a, b = TaskStore(tmp_path / "t.sqlite"), TaskStore(tmp_path / "t.sqlite")
    t = a.add("x", NOW + timedelta(hours=1), now=NOW.timestamp())
    assert [a.claim(t.id), b.claim(t.id)] == [True, False]


def test_an_older_database_migrates_without_losing_tasks(tmp_path):
    db = sqlite3.connect(tmp_path / "t.sqlite")
    db.executescript("""
        CREATE TABLE scheduled_tasks (id TEXT PRIMARY KEY, prompt TEXT NOT NULL, run_at REAL NOT NULL, repeat TEXT NOT NULL DEFAULT '',
            space TEXT, status TEXT NOT NULL DEFAULT 'pending', created_at REAL NOT NULL, last_run REAL, note TEXT NOT NULL DEFAULT '');
        INSERT INTO scheduled_tasks(id, prompt, run_at, repeat, created_at) VALUES ('a1', 'check inbox', 5, 'daily', 1);
    """)
    db.commit()
    db.close()
    [t] = TaskStore(tmp_path / "t.sqlite").pending()
    assert (t.id, t.prompt, t.repeat, t.last_status) == ("a1", "check inbox", "daily", None)


def test_cancel_only_affects_pending(tmp_path):
    s = TaskStore(tmp_path / "t.sqlite")
    t = s.add("x", NOW + timedelta(hours=1), now=NOW.timestamp())
    assert s.cancel(t.id).status == "cancelled" and s.pending() == []
    assert s.cancel(t.id) is None and s.cancel("nope") is None


async def test_tools_through_mcp_schedule_list_cancel_and_report_errors(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    server = build_server(ctx)
    out = await call(server, "schedule_task", prompt="Call Tobias on WhatsApp", in_minutes=30)
    assert out.startswith("Scheduled [") and "Call Tobias on WhatsApp" in out
    tid = out.split("[")[1].split("]")[0]
    assert tid in await call(server, "list_scheduled_tasks")
    assert (await call(server, "schedule_task", prompt="x", at="2020-01-01T01:00")).startswith("Error:")
    assert (await call(server, "schedule_task", prompt="x")).startswith("Error:")
    assert "Cancelled" in await call(server, "cancel_scheduled_task", task_id=tid)
    assert await call(server, "cancel_scheduled_task", task_id=tid) == f"Error: no pending task {tid!r}."
    assert "Nothing is scheduled" in (await call(server, "list_scheduled_tasks")).splitlines()[0]


async def test_the_list_tool_tells_the_truth_about_every_state(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    server, store = build_server(ctx), TaskStore(ctx.settings.db_path("scheduled_tasks.sqlite"))
    now = NOW.timestamp()
    ids = {name: store.add(name, NOW + timedelta(hours=1), repeat=rep, now=now).id
           for name, rep in (("ring mum", ""), ("water plants", ""), ("check inbox", "daily"), ("book gym", ""))}
    for name in ("ring mum", "water plants", "check inbox"):
        store.claim(ids[name], now)
    store.settle(store.get(ids["water plants"]), "failed", "boom", now)
    store.settle(store.get(ids["check inbox"]), "missed", "12 min late", now)
    store.hold(ids["book gym"], "Claude's login on the Mac has expired")
    out = await call(server, "list_scheduled_tasks")
    pending, running, recent = out.split("\n\n")
    assert "check inbox (last run: missed, 12 min late)" in pending and "waiting: Claude's login" in pending
    assert running.startswith("Running now, not finished") and "ring mum" in running and "water plants" not in running
    assert "failed" in recent and "(boom)" in recent and "ring mum" not in recent
    assert "already running" in await call(server, "cancel_scheduled_task", task_id=ids["ring mum"])
    store.claim(ids["check inbox"], now)
    assert "will not repeat again" in await call(server, "cancel_scheduled_task", task_id=ids["check inbox"])


def test_framed_prompt_tells_the_agent_to_act_without_asking(tmp_path):
    s = TaskStore(tmp_path / "t.sqlite")
    t = s.add("ring Tobias", NOW + timedelta(minutes=2), now=NOW.timestamp())
    assert "without asking" in framed(t) and "ring Tobias" in framed(t)


async def test_every_missed_day_is_told_even_if_the_sends_failed_meanwhile(tmp_path):
    store, r = runner(tmp_path, FakeStream())
    store.add("check inbox", NOW + timedelta(minutes=1), repeat="daily", now=NOW.timestamp())
    send, r.notifier.notify = r.notifier.notify, lambda text: "Error: Messages is not running"
    for day in range(2):
        await r.run_due(NOW + timedelta(days=day, hours=1))
    r.notifier.notify = send
    for _ in range(2):
        await r.run_due(NOW + timedelta(days=1, hours=2))
    assert len(r.notifier.sent) == 2 and "15 Dec" in r.notifier.sent[0] and "16 Dec" in r.notifier.sent[1]


async def test_a_reason_in_a_message_has_no_path_but_keeps_the_tools(tmp_path):
    stream, _, r, _ = await fire(tmp_path)
    await stream.end("failed", "Working directory does not exist: /Users/x/Vault/Lisbon Trip/Oni", ["mcp__oni__send_imessage"])
    [text] = r.notifier.sent
    assert "<path>" in text and "Lisbon" not in text and "Trip" not in text and "send_imessage" in text

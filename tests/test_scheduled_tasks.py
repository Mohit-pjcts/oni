from datetime import datetime, timedelta

import pytest

from oni.scheduled_tasks import GRACE_SECONDS, TaskError, TaskRunner, TaskStore, framed, next_after, parse_when
from oni.scheduler import HKT
from oni.tools.server import build_server

from .test_tools import call, make_ctx

NOW = datetime(2026, 12, 15, 0, 59, 0, tzinfo=HKT)


class FakeStream:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    async def submit(self, text, channel="dashboard", pinned=None, prompt=None, **kw):
        if self.fail:
            raise KeyError(pinned)
        self.calls.append({"text": text, "channel": channel, "pinned": pinned, "prompt": prompt})
        return {}


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def notify(self, text):
        self.sent.append(text)


def runner(tmp_path, stream=None):
    store = TaskStore(tmp_path / "t.sqlite")
    return store, TaskRunner(store, stream or FakeStream(), FakeNotifier())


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
    task = store.add("WhatsApp-call Rishabh", NOW + timedelta(minutes=1), space="Internships", now=NOW.timestamp())
    assert await r.run_due(NOW) == []  # not yet
    due = NOW + timedelta(minutes=1, seconds=5)
    assert await r.run_due(due) == [task.id]
    assert await r.run_due(due) == []  # claimed: never fires twice
    (call_,) = stream.calls
    assert call_["channel"] == "scheduled" and call_["pinned"] == "Internships" and call_["text"].startswith("⏰")
    assert "do it now" in call_["prompt"] and "WhatsApp-call Rishabh" in call_["prompt"]
    assert store.get(task.id).status == "done" and store.pending() == []


async def test_repeating_task_is_rearmed_for_the_next_slot(tmp_path):
    store, r = runner(tmp_path)
    task = store.add("check inbox", NOW + timedelta(minutes=1), repeat="daily", now=NOW.timestamp())
    await r.run_due(NOW + timedelta(minutes=1, seconds=1))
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
    assert got.status == "missed" and "could not start" in got.note and r.notifier.sent


def test_cancel_only_affects_pending(tmp_path):
    s = TaskStore(tmp_path / "t.sqlite")
    t = s.add("x", NOW + timedelta(hours=1), now=NOW.timestamp())
    assert s.cancel(t.id).status == "cancelled" and s.pending() == []
    assert s.cancel(t.id) is None and s.cancel("nope") is None


async def test_tools_through_mcp_schedule_list_cancel_and_report_errors(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    server = build_server(ctx)
    out = await call(server, "schedule_task", prompt="Call Rishabh on WhatsApp", in_minutes=30)
    assert out.startswith("Scheduled [") and "Call Rishabh on WhatsApp" in out
    tid = out.split("[")[1].split("]")[0]
    assert tid in await call(server, "list_scheduled_tasks")
    assert (await call(server, "schedule_task", prompt="x", at="2020-01-01T01:00")).startswith("Error:")
    assert (await call(server, "schedule_task", prompt="x")).startswith("Error:")
    assert "Cancelled" in await call(server, "cancel_scheduled_task", task_id=tid)
    assert await call(server, "cancel_scheduled_task", task_id=tid) == f"Error: no pending task {tid!r}."
    assert "Nothing is scheduled" in (await call(server, "list_scheduled_tasks")).splitlines()[0]


def test_framed_prompt_tells_the_agent_to_act_without_asking(tmp_path):
    s = TaskStore(tmp_path / "t.sqlite")
    t = s.add("ring Rishabh", NOW + timedelta(minutes=2), now=NOW.timestamp())
    assert "without asking" in framed(t) and "ring Rishabh" in framed(t)

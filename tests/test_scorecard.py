"""The scorecard on small fake stores: it must count what really happened, not what a store claims."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

import pytest

from evals.scorecard import approval_wait, main, make_window, scorecard, tool_failure
from oni.approvals import Answer
from oni.scheduled_tasks import SCHEMA as TASK_SCHEMA
from oni.scheduler import HKT
from oni.threads import MESSAGE_COLUMNS, THREAD_COLUMNS
from oni.threads import SCHEMA as THREAD_SCHEMA
from oni.trace_store import SCHEMA as TRACE_SCHEMA

DAY1 = datetime(2026, 3, 2, 12, 0, tzinfo=HKT).timestamp()
DAY2 = DAY1 + 86400
BAD = "Error executing tool search_vault: 1 validation error for search_vaultArguments\nquery\n  Field required"


class Stores:
    """Writes stores the way Oni does, but with chosen timestamps."""

    def __init__(self, path):
        path.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.threads, self.traces, self.tasks = (sqlite3.connect(path / f"{n}.sqlite", isolation_level=None)
                                                 for n in ("threads", "traces", "scheduled_tasks"))
        self.threads.executescript(THREAD_SCHEMA)
        for table, wanted in (("threads", THREAD_COLUMNS), ("messages", MESSAGE_COLUMNS)):
            have = {r[1] for r in self.threads.execute(f"PRAGMA table_info({table})")}
            for name, ddl in wanted.items():
                if name not in have:
                    self.threads.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        self.traces.executescript(TRACE_SCHEMA)
        self.tasks.executescript(TASK_SCHEMA)

    def put(self, db, table, **row):
        db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def add_column(self, db, table, name):
        if name not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT")

    def thread(self, tid, kind="space", base=0, at=DAY1):
        self.put(self.threads, "threads", id=tid, title="Secret title", kind=kind, base_tokens=base, created_at=at, updated_at=at)

    def message(self, tid, turn=None, channel="dashboard", at=DAY1, **more):
        self.put(self.threads, "messages", thread_id=tid, role="user", content="secret words", created_at=at, channel=channel,
                 turn_id=turn, **more)

    def turn(self, tid, turn, *events, at=DAY1, prompt="secret words", model="sonnet"):
        for after, kind, data in ((0, "prompt", {"text": prompt}), (0, "turn_started", {"model": model}), *events):
            self.put(self.traces, "trace_events", turn_id=turn, thread_id=tid, ts=at + after, type=kind, data=json.dumps(data))

    def task(self, tid, status="done", last_run=DAY1, repeat="", note="submitted to the Stream"):
        self.put(self.tasks, "scheduled_tasks", id=tid, prompt="secret words", run_at=DAY1, repeat=repeat, status=status,
                 created_at=DAY1, last_run=last_run, note=note)


def result(after, cost=0.01, is_error=False, session="s1"):
    return (after, "result", {"text": "secret words", "session_id": session, "is_error": is_error, "cost_usd": cost, "turns": 1})


def error(after, kind="engine"):
    return (after, "error", {"message": "secret words", "kind": kind})


@pytest.fixture
def stores(tmp_path):
    return Stores(tmp_path / "stores")


def test_success_is_counted_per_channel_and_per_job_kind(stores):
    stores.thread("a")
    stores.thread("j", kind="sweep")
    for turn, channel, events in (("1", "dashboard", [result(1)]), ("2", "dashboard", [error(1), result(1, is_error=True)]),
                                  ("3", "talk", [error(1), (1, "engine_switch", {}), result(2)]),
                                  ("4", "talk", []), ("5", "talk", [error(1, "cancelled")])):
        stores.message("a", turn, channel)
        stores.turn("a", turn, *events)
    stores.turn("j", "6", error(1))
    stores.turn("j", "8", error(1, "cancelled"), result(1, is_error=True))  # stopped: the engine still sends a result
    stores.turn("gone", "7", result(1))
    turns = scorecard(stores.path)["turns"]
    assert turns["by_channel"]["dashboard"] == {"turns": 2, "success_rate": 0.5, "failed": 1, "ok": 1}
    # a failover's Codex result is an answer; a turn with no result is not; a cancelled one is neither
    assert turns["by_channel"]["talk"] == {"turns": 3, "success_rate": 0.5, "ok": 1, "stopped": 1, "unfinished": 1}
    assert turns["by_channel"]["deleted thread"]["ok"] == 1
    assert turns["by_background_job"] == {"sweep": {"turns": 2, "success_rate": 0.0, "failed": 1, "stopped": 1}}


def test_argument_failures_are_separate_from_other_tool_failures(stores):
    def call(i, name, preview=None, agent=None):
        return [(i, "tool_use", {"id": str(i), "name": name, "input": {}, "agent": agent}),
                (i, "tool_result", {"id": str(i), "ok": preview is None, "preview": preview or "fine"})]

    stores.thread("a")
    stores.turn("a", "1", *call(1, "mcp__oni__search_vault", BAD), *call(2, "mcp__oni__search_vault"),
                *call(3, "mcp__oni__send_imessage", "send_imessage needs the arguments recipient, message (missing: message)."),
                *call(4, "mcp__oni__send_imessage", "Mohit declined this action."), *call(5, "Bash", "Exit code 1"),
                (6, "tool_use", {"id": "6", "name": "Bash", "input": {}}), result(7))
    tools = scorecard(stores.path)["tools"]
    assert (tools["calls"], tools["failed"], tools["bad_arguments"], tools["failed_for_other_reasons"]) == (6, 5, 2, 3)
    assert (tools["first_calls_in_a_session"], tools["first_calls_with_bad_arguments"]) == (3, 2)
    assert tools["failures_by_reason"] == {"bad_arguments": 2, "denied": 1, "other": 1, "no_result": 1}
    assert tools["tools_with_failures"]["search_vault"] == {"calls": 2, "bad_arguments": 1}


@pytest.mark.parametrize("preview, why", [
    ('{"result":"Error: invalid_grant"}', "returned_an_error"),
    ("[{'type': 'text', 'text': 'Error: no such note'}]", "returned_an_error"),
    ("Error: pass the note's relative path", "bad_arguments"),
    ('{"result":"Error: MCP error 1: Input validation error"}', "bad_arguments"),
    ('{"result":"Fixed the Error: page"}', None),
    *[(a.value, "denied") for a in (Answer.DECLINED, Answer.TIMED_OUT, Answer.STOPPED)],
])
def test_an_error_returned_as_text_is_a_failure(preview, why):
    assert tool_failure({"ok": why != "denied", "preview": preview}) == why


def test_speed_leaves_out_approval_waits_failed_turns_subagents_and_jobs(stores):
    stores.thread("a")
    stores.thread("j", kind="brief")
    stores.turn("a", "1", (2, "tool_use", {"id": "x", "name": "Bash"}), (3, "approval_request", {"id": "p"}),
                (5, "text", {"text": "secret words", "agent": "sub"}), (103, "approval_resolved", {"id": "p", "approved": True}),
                (106, "text", {"text": "secret words"}), result(107))
    stores.turn("a", "2", (0.1, "text", {"text": "login expired"}), error(0.1), result(0.1, is_error=True))
    stores.turn("j", "3", (50, "text", {"text": "secret words"}), result(50))
    speed = scorecard(stores.path)["space_turn_speed"]
    assert speed["first_activity_s"] == {"n": 1, "median": 2.0, "p90": 2.0}
    assert speed["first_text_s"] == {"n": 1, "median": 6.0, "p90": 6.0}
    assert speed["whole_turn_s"]["median"] == 7.0 and speed["turns_that_waited_for_approval"] == 1


def test_overlapping_approvals_are_not_subtracted_twice():
    ask, done = "approval_request", "approval_resolved"
    turn = {"events": [(1, ask, {"id": "a"}), (2, ask, {"id": "b"}), (5, done, {"id": "a"}), (9, done, {"id": "b"}), (20, ask, {"id": "c"})]}
    assert approval_wait(turn, 15) == 8 and approval_wait(turn, 25) == 13


def test_a_task_marked_done_whose_turn_failed_is_not_completed(stores):
    stores.thread("a")
    for tid, turn, last in (("t1", "1", result(1)), ("t2", "2", error(1))):
        stores.task(tid)
        stores.message("a", turn, "scheduled")
        stores.turn("a", turn, last, prompt=f"[Scheduled task {tid}, set earlier] secret words")
    stores.task("t3", status="missed", note="30 min late: Oni was not running")
    stores.task("t4", status="pending", repeat="daily", note="30 min late: Oni was not running")
    card = scorecard(stores.path)["scheduled_tasks"]
    assert card["runs_by_real_outcome"] == {"completed": 1, "failed": 1} and card["completion_rate"] == 0.5
    assert card["recorded_done_but_not_completed"] == 1 and card["missed"] == 2


def test_newer_task_columns_and_statuses_are_believed_only_when_the_trace_agrees(stores):
    stores.add_column(stores.tasks, "scheduled_tasks", "last_status")
    stores.add_column(stores.threads, "messages", "state")
    stores.thread("a")
    for tid, status, last_status, events in (("t1", "failed", None, [error(1)]), ("t2", "pending", "failed", [error(1)]),
                                              ("t3", "done", None, [error(1)]), ("t4", "running", None, [])):
        stores.task(tid, status=status)
        stores.tasks.execute("UPDATE scheduled_tasks SET last_status=? WHERE id=?", (last_status, tid))
        stores.message("a", "r" + tid, "scheduled", state={"t3": "done", "t4": "running"}.get(tid, "failed"))
        stores.turn("a", "r" + tid, *events, prompt=f"[Scheduled task {tid}, set earlier] secret words")
    card = scorecard(stores.path)["scheduled_tasks"]
    assert card["runs_by_real_outcome"] == {"failed": 3, "running": 1} and card["completion_rate"] == 0.0
    assert card["recorded_done_but_not_completed"] == 1  # only t3 lied


def test_message_states_settle_what_the_trace_cannot(stores):
    stores.add_column(stores.threads, "messages", "state")
    stores.thread("a")
    for turn, state, events in (("1", "stopped", [result(1, is_error=True)]), ("2", "interrupted", []), ("3", "running", []),
                                ("4", "done", [result(1)]), ("5", "done", [error(1)])):
        stores.message("a", turn, state=state)
        stores.turn("a", turn, *events)
    stores.message("a", None, state="interrupted")  # lost while still queued: it never got a turn
    got = scorecard(stores.path)["turns"]["by_channel"]["dashboard"]
    assert got == {"turns": 6, "success_rate": 0.25, "failed": 1, "interrupted": 2, "ok": 1, "running": 1, "stopped": 1}


def test_cost_is_the_increase_of_the_sessions_running_total(stores):
    stores.thread("a")
    stores.turn("a", "1", result(1, cost=0.10))
    stores.turn("a", "2", result(1, cost=0.25), at=DAY2)
    stores.turn("a", "3", result(1, cost=0.02, session="s2"), at=DAY2)
    cost = scorecard(stores.path)["api_equivalent_cost"]
    assert cost["total_usd"] == 0.27 and cost["by_kind_and_model"]["space/sonnet"]["per_turn_usd"]["n"] == 3
    only_day2 = scorecard(stores.path, make_window(since=date(2026, 3, 3)))
    assert only_day2["api_equivalent_cost"]["total_usd"] == 0.17  # the first turn still sets the baseline


def test_window_is_whole_hong_kong_days_with_gaps():
    inside = make_window(date(2026, 3, 1), date(2026, 3, 3), [(date(2026, 3, 2), date(2026, 3, 2))])
    at = lambda d, h: datetime(2026, 3, d, h, tzinfo=HKT).timestamp()
    assert [inside(at(*x)) for x in ((1, 0), (2, 0), (2, 23), (3, 0), (3, 23), (4, 0))] == [True, False, False, True, True, False]


def test_first_call_tokens_and_thread_counts(stores):
    for tid, kind, base in (("a", "space", 20000), ("b", "space", 22000), ("c", "sweep", 0)):
        stores.thread(tid, kind=kind, base=base)
    card = scorecard(stores.path)
    assert card["first_call_tokens"] == {"space": {"n": 2, "median": 21000, "p90": 22000}}
    assert card["threads_by_kind"] == {"space": 2, "sweep": 1} and card["stores_now"]["rows"]["threads"] == 3


def test_cli_changes_nothing_and_prints_no_content(stores, capsys):
    stores.thread("a")
    stores.message("a", "1")
    stores.turn("a", "1", (1, "tool_use", {"id": "x", "name": "Bash", "input": {"command": "secret words"}}),
                (2, "tool_result", {"id": "x", "ok": False, "preview": "secret words"}), result(3))
    stores.task("t1")
    for db in (stores.threads, stores.traces, stores.tasks):
        db.close()
    before = {p.name: p.read_bytes() for p in stores.path.iterdir()}
    main(["--data-dir", str(stores.path), "--json", "--since", "2026-03-01"])
    out = capsys.readouterr().out
    assert json.loads(out)["period"]["since"] == "2026-03-01" and json.loads(out)["tools"]["calls"] == 1
    main(["--data-dir", str(stores.path), "--exclude", "2026-03-02"])
    assert "secret" not in (out + capsys.readouterr().out).lower()
    assert {p.name: p.read_bytes() for p in stores.path.iterdir()} == before


def test_reads_rows_still_in_the_write_ahead_log(stores):
    stores.threads.execute("PRAGMA journal_mode=WAL")
    stores.thread("a")
    assert scorecard(stores.path)["threads_by_kind"] == {"space": 1}


def test_old_or_missing_stores_do_not_crash(tmp_path, capsys):
    main(["--data-dir", str(tmp_path)])
    db = sqlite3.connect(tmp_path / "threads.sqlite", isolation_level=None)
    db.executescript("CREATE TABLE threads (id TEXT, created_at REAL); INSERT INTO threads VALUES ('a', 1);"
                     "CREATE TABLE messages (thread_id TEXT, role TEXT, created_at REAL); INSERT INTO messages VALUES ('a', 'user', 1);")
    assert scorecard(tmp_path)["threads_by_kind"] == {"chat": 1}
    with pytest.raises(SystemExit):
        main(["--data-dir", str(tmp_path / "nowhere")])

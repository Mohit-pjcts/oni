"""What uses the limits: a turn's own share of a session's running totals, and the report behind the Cost tab."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from oni import quick, router, working_log
from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.engine.failover import FailoverEngine
from oni.jobs import run_job
from oni.scheduler import HKT
from oni.server import create_app
from oni.threads import ThreadStore
from oni.token_log import TokenLog, claude_use, codex_use
from oni.turns import TurnManager
from oni.usage import UsageTracker

from .fake_codex import Rig, Session
from .fakes import factory
from .fakes import result as result_message
from .test_server import FakeEngine, client_for

NOON = datetime(2026, 12, 22, 12, tzinfo=HKT).timestamp()
DAY = 86400


def sdk(fresh=0, read=0, write=0, out=0, cost=0.0) -> dict:
    """One model's totals as the SDK reports them."""
    return {"inputTokens": fresh, "cacheReadInputTokens": read, "cacheCreationInputTokens": write, "outputTokens": out, "costUSD": cost}


def result(models: dict, resumed=False, session="s1", turn: dict | None = None) -> dict:
    return {"session_id": session, "tokens": claude_use(models, turn, resumed)}


@pytest.fixture
def log(tmp_path):
    now = [NOON]
    store = TokenLog(tmp_path / "tokens.sqlite", clock=lambda: now[0])
    store.now = now  # type: ignore[attr-defined]
    return store


def ask(log, data, *, space="Garden", channel="dashboard", job=None, engine="claude", turn="t1"):
    log.turn(TurnRequest("th", "hi", space=space, channel=channel, job=job, turn_id=turn), engine, data)


def test_a_turn_counts_only_what_the_session_grew_by(log):
    ask(log, result({"claude-sonnet": sdk(10, 1000, 500, 50, 0.02)}))
    ask(log, result({"claude-sonnet": sdk(15, 4000, 700, 90, 0.03)}, resumed=True), turn="t2")
    use = log.report()["today"]["claude"]
    assert (use["fresh"], use["cache_read"], use["cache_write"], use["output"], use["turns"]) == (15, 4000, 700, 90, 2)
    rows = log._db.execute("SELECT fresh, cache_read, weight FROM used ORDER BY id").fetchall()
    assert tuple(rows[1]) == (5, 3000, pytest.approx(0.01))


def test_a_subagents_model_is_counted_with_the_turn_that_called_it(log):
    ask(log, result({"claude-haiku": sdk(1, 10, 10, 5, 0.001)}))
    ask(log, result({"claude-haiku": sdk(2, 20, 10, 9, 0.002), "claude-sonnet": sdk(5, 0, 100, 30, 0.01)}, resumed=True), turn="t2")
    use = log.report()["today"]["claude"]
    assert use["turns"] == 2 and [m["name"] for m in use["models"]] == ["claude-sonnet", "claude-haiku"]


def test_totals_that_start_over_are_taken_whole(log):
    ask(log, result({"claude-sonnet": sdk(10, 1000, 500, 50, 0.02)}))
    ask(log, result({"claude-sonnet": sdk(3, 100, 50, 5, 0.002)}, resumed=True), turn="t2")
    assert log.report()["today"]["claude"]["cache_read"] == 1100


def test_a_session_older_than_the_log_is_not_charged_for_its_past(log):
    old = {"claude-sonnet": sdk(100, 900_000, 60_000, 9_000, 1.0)}
    ask(log, result(old, resumed=True, turn={"input_tokens": 2, "cache_read_input_tokens": 30_000, "cache_creation_input_tokens": 400, "output_tokens": 80}))
    use = log.report()["today"]["claude"]
    assert (use["fresh"], use["cache_read"], use["output"]) == (2, 30_000, 80)
    assert 0 < log._db.execute("SELECT weight FROM used").fetchone()["weight"] < 0.05
    ask(log, result({"claude-sonnet": sdk(103, 931_000, 60_500, 9_100, 1.02)}, resumed=True), turn="t2")
    assert log.report()["today"]["claude"]["cache_read"] == 61_000  # from here on the totals are known


@pytest.mark.parametrize("channel, job, kind, space", [
    ("dashboard", None, "chat", "Garden"), (None, None, "chat", "Garden"), ("talk", None, "talk", "Garden"), ("cli", None, "terminal", "Garden"),
    ("phone", None, "phone", "Garden"), ("scheduled", None, "scheduled", "Garden"), (None, "brief", "brief", None), (None, "sweep", "sweep", None),
])
def test_the_kind_of_work_and_its_space(log, channel, job, kind, space):
    ask(log, result({"m": sdk(1, 1, 1, 1, 0.1)}), channel=channel, job=job)
    use = log.report()["today"]["claude"]
    assert use["kinds"][0]["name"] == kind and use["spaces"][0]["name"] == space


def test_shares_go_by_weight_not_by_the_number_of_tokens(log):
    ask(log, result({"m": sdk(0, 1_000_000, 0, 0, 0.1)}, session="a"), channel="talk")
    ask(log, result({"m": sdk(0, 0, 0, 50_000, 0.3)}, session="b"), space=None, turn="t2")
    use = log.report()["today"]["claude"]
    assert [(k["name"], k["share"]) for k in use["kinds"]] == [("chat", 0.75), ("talk", 0.25)]
    assert [s["name"] for s in use["spaces"]] == ["none", "Garden"] and use["cache_share"] == 1.0


def test_today_is_a_hong_kong_day_and_the_week_is_seven_of_them(log):
    for days, turn in ((0, "today"), (1, "yesterday"), (6, "sixth"), (7, "too old")):
        log.now[0] = NOON - days * DAY
        ask(log, result({"m": sdk(1, 0, 0, 0, 0.1)}, session=turn), turn=turn)
    log.now[0] = NOON
    report = log.report()
    assert report["today"]["claude"]["turns"] == 1 and report["week"]["claude"]["turns"] == 3
    assert report["since"] == NOON - 7 * DAY


def test_codex_is_reported_apart_with_its_web_lookups(log):
    total = {"inputTokens": 100, "cachedInputTokens": 60, "outputTokens": 10}
    ask(log, {"session_id": None, "tokens": codex_use([("gpt", total), ("gpt", total)])}, engine="codex")
    week = log.report()["week"]
    assert list(week) == ["codex"] and week["codex"]["cache_share"] == 0.6 and week["codex"]["output"] == 20


def test_nothing_used_and_a_broken_store_are_both_harmless(log, monkeypatch):
    assert log.report() == {"since": None, "today": {}, "week": {}}
    ask(log, {"session_id": "s", "is_error": True})  # an engine that says nothing about tokens
    ask(log, result({}))
    monkeypatch.setattr(log._db, "execute", lambda *a: 1 / 0)
    ask(log, result({"m": sdk(1, 1, 1, 1, 0.1)}))


# ---- from the engines to the page ---------------------------------------------------------------------------------


def claude_engine(threads, script) -> ClaudeEngine:
    return ClaudeEngine(threads, ApprovalBroker(), UsageTracker(), get_settings(), client_factory=factory(script))


async def test_a_conversation_is_counted_turn_by_turn_whether_or_not_its_process_stayed(log):
    totals = iter([sdk(5, 0, 1000, 10, 0.01), sdk(7, 1000, 1100, 30, 0.012), sdk(9, 2100, 1200, 50, 0.014)])

    async def script(options, client):
        yield result_message(model_usage={"claude-sonnet": next(totals)}, usage={"input_tokens": 2, "output_tokens": 20})

    threads = ThreadStore()
    session = threads.create("Garden", project_id="Garden", kind="space")
    engine = claude_engine(threads, script)
    turns = TurnManager(engine, tokens=log)
    for n in range(3):
        if n == 2:
            await engine.close()  # the third message starts a new process that resumes the session
        await turns.start(TurnRequest(session.id, "hi", space="Garden", channel="dashboard")).task
    use = log.report()["today"]["claude"]
    assert (use["fresh"], use["cache_read"], use["cache_write"], use["output"], use["turns"]) == (9, 2100, 1200, 50, 3)
    assert use["kinds"][0]["name"] == "chat" and use["spaces"][0]["name"] == "Garden"


async def test_after_a_failover_the_turn_is_put_down_to_codex(log):
    async def script(s: Session) -> None:
        s.note("thread/tokenUsage/updated", tokenUsage={"total": {"inputTokens": 50, "cachedInputTokens": 20, "outputTokens": 5}})
        s.say("done")

    async def at_the_limit(options, client):
        yield result_message(is_error=True, api_error_status=429)

    rig = Rig(script)
    engine = FailoverEngine(claude_engine(rig.threads, at_the_limit), rig.engine, UsageTracker())
    await TurnManager(engine, tokens=log).start(TurnRequest(rig.threads.create("t").id, "hi")).task
    week = log.report()["week"]
    assert list(week) == ["codex"] and week["codex"]["models"][0]["name"] == "gpt-test" and week["codex"]["fresh"] == 30


async def test_a_job_and_a_quick_call_say_what_they_were_for(log, monkeypatch):
    async def script(options, client):
        yield result_message(model_usage={"claude-haiku": sdk(1, 0, 10, 5, 0.001)})

    async def query(prompt, options):
        yield result_message(model_usage={"claude-haiku": sdk(1, 0, 10, 5, 0.001)})

    threads = ThreadStore()
    turns = TurnManager(claude_engine(threads, script), tokens=log)
    await run_job(threads, turns, UsageTracker(), kind="brief", title="Brief", prompt="go")
    monkeypatch.setattr(quick, "query", query)
    monkeypatch.setattr(quick, "tokens", log)
    await working_log.ASK("s", "p")
    await router.ASK("s", "p")
    assert await quick.probe() is None
    kinds = log.report()["today"]["claude"]["kinds"]
    assert {k["name"] for k in kinds} == {"brief", "working_log", "filing", "check"}


async def test_the_cost_tab_reads_it_on_this_mac_only():
    app = create_app(engine=FakeEngine(), schedule_jobs=False)
    quick.tokens.add("chat", "claude", claude_use({"m": sdk(1, 1, 1, 1, 0.1)}, None, False), "s", "Garden")
    async with client_for(app) as c:
        report = (await c.get("/cost/use")).json()
    assert report["today"]["claude"]["spaces"][0]["name"] == "Garden"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://100.64.0.2") as c:
        assert (await c.get("/cost/use")).status_code == 403

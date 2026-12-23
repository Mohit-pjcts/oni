"""Which model answers and with how much effort: the saved choice, its endpoint, and every place that follows it."""

from __future__ import annotations

import pytest
from claude_agent_sdk import AssistantMessage, TextBlock

from oni import choice
from oni.approvals import ApprovalBroker
from oni.choice import Choice
from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.launcher import build_command
from oni.server import create_app
from oni.threads import ThreadStore
from oni.usage import UsageTracker

from .fakes import FakeClient, factory, result
from .helpers import TAILNET, FakeEngine, client


@pytest.fixture(autouse=True)
def nothing_in_env(monkeypatch):
    monkeypatch.delenv("ONI_MODEL", raising=False)
    monkeypatch.delenv("ONI_EFFORT", raising=False)
    FakeClient.started.clear()


def test_the_default_is_sonnet_5_6_and_env_can_set_another(monkeypatch, tmp_path):
    assert choice.load(tmp_path) == Choice("claude-sonnet-5-6", "medium")
    monkeypatch.setenv("ONI_MODEL", "opus")
    monkeypatch.setenv("ONI_EFFORT", "HIGH")
    assert choice.load(tmp_path) == Choice("claude-opus-5-6", "high")
    monkeypatch.setenv("ONI_EFFORT", "enormous")
    assert choice.load(tmp_path).effort == "medium"


@pytest.mark.parametrize("text", ["", "{", "[]", '{"model": "gone", "effort": 7}'])
def test_a_broken_file_means_the_default_and_never_an_error(tmp_path, text):
    (tmp_path / choice.FILE).write_text(text)
    assert choice.load(tmp_path) == Choice("claude-sonnet-5-6", "medium")


def test_a_saved_choice_wins_over_env_and_leaves_no_other_file(monkeypatch, tmp_path):
    monkeypatch.setenv("ONI_MODEL", "opus")
    choice.save(tmp_path, Choice("claude-haiku-5-5", "low"))
    assert choice.load(tmp_path) == Choice("claude-haiku-5-5", "low")
    assert [p.name for p in tmp_path.iterdir()] == [choice.FILE]


async def test_the_page_reads_and_changes_it_on_this_mac_only():
    app = create_app(engine=FakeEngine(), schedule_jobs=False)
    async with client(app) as c:
        seen = (await c.get("/model")).json()
        assert (seen["model"], seen["effort"]) == ("claude-sonnet-5-6", "medium")
        assert [m["name"] for m in seen["models"]] == ["Sonnet 5.6", "Opus 5.6", "Haiku 5.5"] and seen["efforts"] == list(choice.EFFORTS)
        assert (await c.put("/model", json={"effort": "high"})).json()["model"] == "claude-sonnet-5-6"
        assert (await c.put("/model", json={"model": "claude-opus-5-6"})).json()["effort"] == "high"
        assert (await c.put("/model", json={"model": "gpt"})).status_code == 422 == (await c.put("/model", json={"effort": "huge"})).status_code
    assert choice.load(get_settings().data_dir) == Choice("claude-opus-5-6", "high")
    async with client(app, TAILNET) as far:
        assert (await far.get("/model")).status_code == 403 == (await far.put("/model", json={"effort": "low"})).status_code


async def test_the_next_message_uses_a_new_choice_and_background_work_does_not():
    async def answer(options, fake):
        yield AssistantMessage(content=[TextBlock(text="ok")], model="m")
        yield result(options.resume or "sdk", "ok")

    threads = ThreadStore()
    engine = ClaudeEngine(threads, ApprovalBroker(), UsageTracker(), client_factory=factory(answer))
    thread = threads.create(kind="space")

    async def used(**kw):
        events = [e async for e in engine.run_turn(TurnRequest(thread.id, "hi", **kw))]
        started = events[0].data
        options = FakeClient.started[-1].options
        assert (started["model"], started["effort"]) == (options.model, options.effort)
        return options.model, options.effort

    assert await used() == ("claude-sonnet-5-6", "medium")
    assert await used() == ("claude-sonnet-5-6", "medium") and len(FakeClient.started) == 1  # the same process
    choice.save(get_settings().data_dir, Choice("claude-opus-5-6", "xhigh"))
    assert await used() == ("claude-opus-5-6", "xhigh") and len(FakeClient.started) == 2
    assert FakeClient.started[-1].options.resume == "sdk"  # and still the same conversation
    assert await used(model="haiku") == ("claude-haiku-5-5", "xhigh")
    assert await used(background=True) == ("haiku", None)
    await engine.close()


def test_the_terminal_follows_it():
    choice.save(get_settings().data_dir, Choice("claude-opus-5-6", "low"))
    argv, _ = build_command()
    assert argv[argv.index("--model") + 1] == "claude-opus-5-6" and argv[argv.index("--effort") + 1] == "low"

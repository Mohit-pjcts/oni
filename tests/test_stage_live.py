import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from oni import stage_live
from oni.fanout import Watcher
from oni.stage_live import OFF, Glance, glances
from oni.status_routes import build_status_router


def state(status="running", hearing=None, outcome=None, **task):
    return {"hearing": hearing, "runs": [{"runId": "run-1", "status": status, "outcome": outcome, "tasks": [
        {"app": "Safari", "status": "running", "goal": "open the travel page", "now": "thinking", **task}]}]}


def step(run, acted):
    return {"type": "step", "runId": run, "acted": acted, "items": ["a control nobody asked about"]}


def test_a_glance_follows_words_steps_and_the_result():
    g = Glance()
    assert g.view()["phase"] == "idle"
    g.feed("state", {"hearing": "open Safari and", "runs": []})
    assert (g.view()["phase"], g.view()["words"]) == ("listening", "open Safari and")
    g.feed("state", state(hearing="open Safari and go to the travel page"))
    for n in range(6):
        assert g.feed("line", step("run-1", f"click {n}"))
    view = g.view()
    assert view["phase"] == "acting"
    assert view["steps"] == ["click 2", "click 3", "click 4", "click 5"]
    assert "nobody asked" not in json.dumps(view)  # no window contents beyond the step's own words
    g.feed("state", state("finished", outcome="done", answer="It is open."))
    assert (g.view()["phase"], g.view()["tasks"][0]["answer"]) == ("done", "It is open.")


@pytest.mark.parametrize(("status", "outcome", "phase"), [
    ("stopped", None, "stopped"), ("error", "failed", "failed"), ("finished", "partial", "failed"), ("finished", "done", "done")])
def test_how_a_run_ended(status, outcome, phase):
    g = Glance()
    g.feed("state", state(status, outcome=outcome))
    assert g.view()["phase"] == phase


def test_a_new_request_replaces_the_last_result():
    g = Glance()
    g.feed("state", state("finished", outcome="done", answer="It is open."))
    g.feed("state", {**state("finished", outcome="done", answer="It is open."), "hearing": "now close it"})
    assert g.view() == {**OFF, "phase": "listening", "words": "now close it"}


def test_an_old_runs_steps_are_not_shown_for_a_new_one():
    g = Glance()
    g.feed("line", step("run-0", "click Old"))
    g.feed("state", state())
    assert g.view()["steps"] == []


async def test_stage_being_off_is_said_once_and_never_starts_it(monkeypatch):
    seen = []

    class Client:
        def connection(self):
            seen.append(1)
            return "http://127.0.0.1:9", ""

    monkeypatch.setattr(stage_live, "StageClient", Client)
    feed = glances(retry=0)
    assert await anext(feed) == OFF


def test_stop_reaches_stage_and_says_when_it_could_not(monkeypatch):
    app = FastAPI()
    app.include_router(stage_live.router)
    app.dependency_overrides[stage_live.require_local_client] = lambda: None
    monkeypatch.setenv("STAGE_URL", "http://127.0.0.1:3999")
    sent = []

    def answer(request):
        sent.append(request.url.path)
        if len(sent) > 1:
            raise httpx.ConnectError("off")
        return httpx.Response(200, json={"ok": True, "stopped": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(stage_live.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    with TestClient(app) as client:
        assert client.post("/stage/stop").json() == {"stopped": True}
        assert client.post("/stage/stop").status_code == 502
    assert sent == ["/api/stop"] * 2


def test_the_feed_stays_on_this_mac():
    app = FastAPI()
    app.include_router(stage_live.router)
    with TestClient(app, client=("203.0.113.9", 1)) as client:
        assert client.post("/stage/stop").status_code == 403


async def test_the_pages_live_feed_carries_what_stage_does(monkeypatch):
    """Through the route itself, and the watch on Stage ends with the page."""
    ended = []

    async def scripted():
        try:
            yield {**OFF, "phase": "listening", "words": "open Safari"}
            await asyncio.sleep(60)
        finally:
            ended.append(True)

    monkeypatch.setattr(stage_live, "glances", scripted)
    turns = SimpleNamespace(watch=lambda: Watcher(10), unwatch=lambda q: ended.append("unwatched"))
    api = build_status_router(None, None, None, turns, None, None, {}, None)
    route = next(r for r in api.routes if r.path == "/live")
    body = (await route.endpoint()).body_iterator
    event = await asyncio.wait_for(anext(body), 2)
    assert event["event"] == "stage"
    assert json.loads(event["data"])["data"]["words"] == "open Safari"
    await body.aclose()
    assert ended == ["unwatched", True]

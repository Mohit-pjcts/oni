import asyncio

import httpx
import pytest

from oni.events import Event
from oni.server import create_app

from .test_server import FakeEngine


def eleven(limit=51434, used=6201, status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["xi-api-key"] == "el-test"
        if request.url.path.endswith("/user/subscription"):
            return httpx.Response(200, json={"character_limit": limit, "character_count": used})
        if request.url.path.endswith("/get-signed-url"):
            assert request.url.params["agent_id"] == "agent_x"
            return httpx.Response(status, json={"signed_url": "wss://example/sess?token=abc"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test")
    monkeypatch.setenv("ELEVENLABS_AGENT_ID", "agent_x")
    a = create_app(engine=FakeEngine(), schedule_jobs=False)
    a.state.voice_http = eleven()
    return a


def client(app, base="http://127.0.0.1"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)


async def test_session_returns_signed_url_and_one_reused_voice_thread(app):
    async with client(app) as c:
        a = (await c.get("/voice/session")).json()
        b = (await c.get("/voice/session")).json()
        assert a["signed_url"].startswith("wss://") and a["credits_left"] == 51434 - 6201 and a["agent_id"] == "agent_x"
        assert a["thread_id"] == b["thread_id"]  # the same "Voice" thread every time
        assert [t["title"] for t in (await c.get("/threads")).json()].count("Voice") == 1


async def test_session_refuses_on_low_credits_missing_agent_and_off_loopback(app, monkeypatch):
    app.state.voice_http = eleven(limit=10000, used=8000)  # 2,000 left < the 3,000 floor
    async with client(app) as c:
        r = await c.get("/voice/session")
        assert r.status_code == 503 and "Not enough ElevenLabs credits" in r.json()["detail"] and "overage" in r.json()["detail"]
    app.state.voice_http = eleven()
    monkeypatch.delenv("ELEVENLABS_AGENT_ID")
    async with client(app) as c:
        assert "create_voice_agent" in (await c.get("/voice/session")).json()["detail"]
    async with client(app, "http://100.64.0.5") as c:  # tailnet host: no signed URLs, no ask
        assert (await c.get("/voice/session")).status_code == 403
        assert (await c.post("/voice/ask", json={"request": "hi"})).status_code == 403


async def test_credits_endpoint_flags_low_balance_and_is_loopback_only(app):
    async with client(app) as c:
        assert (await c.get("/voice/credits")).json() == {"credits_left": 45233, "floor": 3000, "low": False}
        app.state.voice_http = eleven(limit=10000, used=8000)
        assert (await c.get("/voice/credits")).json()["low"] is True
    async with client(app, "http://100.64.0.5") as c:
        assert (await c.get("/voice/credits")).status_code == 403


async def test_ask_oni_runs_a_normal_turn_in_the_voice_thread(app):
    async with client(app) as c:
        r = (await c.post("/voice/ask", json={"request": "what is on today"})).json()
        assert r["text"].startswith("echo: what is on today") and "read aloud" in r["text"]
        [turn] = (await c.get("/history/turns")).json()  # visible in History under the Voice thread
        assert turn["thread_title"] == "Voice" and turn["prompt"].startswith("what is on today")


class Slow(FakeEngine):
    async def run_turn(self, request):
        yield Event("turn_started", {})
        await asyncio.sleep(0.5)
        yield Event("result", {"text": "late"})


class Gated(FakeEngine):
    async def run_turn(self, request):
        yield Event("approval_request", {"id": "a1", "tool": "send_email", "input": {}})
        await asyncio.sleep(0.3)
        yield Event("result", {"text": "sent"})


async def test_ask_oni_says_so_when_slow_or_waiting_for_approval(monkeypatch):
    for engine, expect in ((Slow(), "still running"), (Gated(), "approval")):
        a = create_app(engine=engine, schedule_jobs=False)
        async with client(a) as c:
            r = (await c.post("/voice/ask", json={"request": "x", "timeout_s": 0.1})).json()
            assert expect in r["text"]
            await asyncio.sleep(0.6)  # let the background turn finish before the app is dropped

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage

from oni.events import Event
from oni.phone import PHONE_MARKER, PhoneStore, action_for, age_text, strip_marker
from oni.server import create_app
from oni.tools.server import build_server

from .fakes import result
from .test_engine import collect, make_engine
from .test_tools import call, make_ctx


def test_action_for_maps_only_the_three_phone_tools():
    assert action_for("mcp__oni__open_app_on_phone", {"name": "Maps"}) == {"type": "open_app", "name": "Maps"}
    assert action_for("mcp__oni__open_url_on_phone", {"url": "https://x.y"}) == {"type": "open_url", "url": "https://x.y"}
    assert action_for("mcp__oni__run_shortcut_on_phone", {"name": "Goodnight"}) == {"type": "run_shortcut", "name": "Goodnight"}
    assert action_for("mcp__oni__run_shortcut", {"name": "x"}) is None  # the Mac's gated one
    assert action_for("Bash", {}) is None


async def test_engine_emits_phone_action_only_after_a_successful_result():
    async def script(options, client):
        yield AssistantMessage(content=[ToolUseBlock(id="a", name="mcp__oni__open_app_on_phone", input={"name": "Maps"}),
                                        ToolUseBlock(id="b", name="mcp__oni__open_url_on_phone", input={"url": "https://bad"})], model="m")
        yield UserMessage(content=[ToolResultBlock(tool_use_id="a", content="ok", is_error=False),
                                   ToolResultBlock(tool_use_id="b", content="boom", is_error=True)])
        yield result()

    engine, threads, _ = make_engine(script)
    t = threads.create("t")
    events = await collect(engine, t.id, "open maps")
    actions = [e.data for e in events if e.type == "phone_action"]
    assert actions == [{"type": "open_app", "name": "Maps"}]  # the failed call produced no action


def test_health_snapshot_keeps_only_the_latest_and_states_its_age(tmp_path):
    store = PhoneStore(tmp_path / "p.sqlite")
    store.save("health", "steps 1000")
    store.save("health", "steps 5000")
    assert store.get("health").content == "steps 5000" and store.get("sleep") is None
    old = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    assert age_text(old) == "5 hours ago" and age_text(datetime.now(UTC).isoformat()) == "just now"


async def test_health_tool_through_mcp(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.extras["phone"] = PhoneStore(tmp_path / "p.sqlite")
    server = build_server(ctx)
    assert "has ever been synced" in await call(server, "get_latest_health_snapshot")
    ctx.extras["phone"].save("health", "steps 5000")
    out = await call(server, "get_latest_health_snapshot")
    assert "steps 5000" in out and "just now" in out
    assert "Will open the 'Maps' app" in await call(server, "open_app_on_phone", name="Maps")


class PhoneEngine:
    name = "fake"

    def __init__(self, script):
        self.script, self.requests = script, []

    async def run_turn(self, request):
        self.requests.append(request)
        for e in self.script(request):
            yield e

    async def stop(self, t):
        return False


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://100.64.0.2")


async def test_phone_turn_returns_reply_and_actions_in_the_stream(tmp_path):
    engine = PhoneEngine(lambda r: [Event("phone_action", {"type": "open_app", "name": "Maps"}), Event("result", {"text": "Opening Maps.", "is_error": False})])
    app = create_app(engine=engine, schedule_jobs=False)
    async with client(app) as c:
        a = (await c.post("/phone/turn", json={"message": "open maps", "location": "Central"})).json()
        b = (await c.post("/phone/turn", json={"message": "again"})).json()
    assert a["content"] == "Opening Maps." and a["phone_actions"] == [{"type": "open_app", "name": "Maps"}] and a["type"] == "message"
    assert a["thread_id"] == b["thread_id"]
    assert [(m["content"], m["channel"]) for m in app.state.threads.stream()] == [("open maps", "phone"), ("again", "phone")]
    req = engine.requests[0]
    assert req.prompt.startswith(PHONE_MARKER) and "open maps" in req.prompt and "Central" in req.prompt


async def test_phone_turn_declines_approvals_and_says_so(tmp_path):
    from oni.approvals import ApprovalBroker

    approvals = ApprovalBroker(timeout_s=5)

    async def run_turn(request):
        yield Event("turn_started", {})
        granted = asyncio.ensure_future(approvals.request(request.thread_id, "mcp__oni__send_email", {}, "sends", _noop))
        await asyncio.sleep(0.05)
        yield Event("approval_request", {"id": approvals.pending()[0].id, "tool": "mcp__oni__send_email"})
        assert await granted is False  # the endpoint declined it
        yield Event("result", {"text": "", "is_error": False})

    async def _noop(_e):
        pass

    class E:
        name = "fake"

        def run_turn(self, request):
            return run_turn(request)

        async def stop(self, t):
            return False

    app = create_app(engine=E(), approvals=approvals, schedule_jobs=False)
    async with client(app) as c:
        out = (await c.post("/phone/turn", json={"message": "email my boss"})).json()
    assert "held back send_email" in out["content"] and out["phone_actions"] == []


async def test_health_sync_endpoint_and_marker_stripped(tmp_path):
    app = create_app(engine=PhoneEngine(lambda r: [Event("result", {"text": "ok", "is_error": False})]), schedule_jobs=False)
    async with client(app) as c:
        r = (await c.post("/phone/health-sync", json={"content": "steps 7000"})).json()
    assert r["kind"] == "health" and app.state.phone.get("health").content == "steps 7000"
    assert strip_marker(PHONE_MARKER + "\n\nI prefer oat milk") == "I prefer oat milk" and strip_marker("plain") == "plain"


async def test_backend_serves_the_built_dashboard_without_shadowing_the_api(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>oni dashboard</html>")
    (dist / "manifest.webmanifest").write_text("{}")
    (dist / "assets").mkdir()
    (dist / "assets/index-a1b2.js").write_text("let oni = 1;" * 500)
    monkeypatch.setenv("ONI_DASHBOARD_DIR", str(dist))
    from oni.config import get_settings

    app = create_app(engine=PhoneEngine(lambda r: []), settings=get_settings(), schedule_jobs=False)
    async with client(app) as c:
        assert "oni dashboard" in (await c.get("/")).text
        assert (await c.get("/manifest.webmanifest")).status_code == 200
        script = await c.get("/assets/index-a1b2.js", headers={"accept-encoding": "gzip"})
        assert script.headers["content-encoding"] == "gzip" and script.text == "let oni = 1;" * 500  # the phone's line is slow
        assert "immutable" in script.headers["cache-control"] and (await c.get("/")).headers["cache-control"] == "no-cache"
        assert (await c.get("/health")).json()["status"] == "ok"  # API routes win over the static mount
        assert (await c.get("/threads")).status_code == 200
        assert (await c.get("/automations")).status_code == 403  # remote client still refused

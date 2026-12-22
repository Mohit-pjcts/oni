import asyncio
import json
import time

import httpx
import pytest
from claude_agent_sdk import AssistantMessage, TextBlock, ToolPermissionContext

from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.events import Event
from oni.local_only import _is_this_mac
from oni.media import MediaLibrary
from oni.server import create_app
from oni.threads import ThreadStore
from oni.usage import UsageTracker

from .fakes import factory, result


class FakeEngine:
    name = "fake"

    def __init__(self, delay=0.0):
        self.delay = delay
        self.stopped = []

    async def run_turn(self, request: TurnRequest):
        yield Event("turn_started", {"thread_id": request.thread_id})
        await asyncio.sleep(self.delay)
        yield Event("text", {"text": f"echo: {request.prompt}"})
        yield Event("result", {"text": f"echo: {request.prompt}", "is_error": False})

    async def stop(self, thread_id):
        self.stopped.append(thread_id)
        return True


def parse_sse(body: str):
    events = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        name, data = None, None
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
        if name:
            events.append((name, data["data"]))
    return events


def client_for(app, base="http://127.0.0.1"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)


async def test_health_and_thread_crud():
    app = create_app(engine=FakeEngine())
    async with client_for(app) as c:
        h = (await c.get("/health")).json()
        assert h["status"] == "ok" and h["engine"] == "fake" and h["defer_background"] is False
        t = (await c.post("/threads", json={"title": "A"})).json()
        assert (await c.patch(f"/threads/{t['id']}", json={"title": "B"})).json()["title"] == "B"
        assert [x["title"] for x in (await c.get("/threads")).json()] == ["B"]
        assert (await c.delete(f"/threads/{t['id']}")).status_code == 204
        assert (await c.get(f"/threads/{t['id']}/messages")).status_code == 404
        assert (await c.patch("/threads/nope", json={"title": "x"})).status_code == 404


async def test_health_says_who_answers_why_and_until_when():
    usage, soon = UsageTracker(), int(time.time()) + 3600
    app = create_app(engine=FakeEngine(), usage=usage)
    async with client_for(app) as c:
        async def health():
            return (await c.get("/health")).json()

        h = await health()
        assert (h["answering"], h["claude_blocked"], h["codex"]["available"]) == ("claude", None, False)
        usage.stand_in = True
        usage.update({"status": "rejected", "resetsAt": soon})
        h = await health()
        assert (h["answering"], h["claude_blocked"], h["usage"]["resets_at"], h["outage"]) == ("codex", "rate_limit", soon, None)
        assert h["codex"]["ready"] and h["codex"]["back_at"] is None and h["defer_housekeeping"] and not h["defer_background"]
        usage.codex.update({"primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": soon + 60}})
        h = await health()
        assert (h["answering"], h["codex"]["ready"], h["codex"]["back_at"]) == ("claude", False, soon + 60) and h["defer_background"]
        usage.codex.update({"primary": {"usedPercent": 5, "windowDurationMins": 300, "resetsAt": soon + 60}})
        usage.codex.failed()  # for a reason of its own: the next try is the time to name
        assert (await health())["codex"]["back_at"] == pytest.approx(time.time() + usage.codex.RETRY_S, abs=5)


async def test_turn_streams_sse_events():
    app = create_app(engine=FakeEngine())
    async with client_for(app) as c:
        tid = (await c.post("/threads", json={})).json()["id"]
        r = await c.post(f"/threads/{tid}/turns", json={"prompt": "hello"})
        assert r.status_code == 200
        events = parse_sse(r.text)
        assert [n for n, _ in events] == ["turn_started", "text", "result"]
        assert events[1][1]["text"] == "echo: hello"


async def test_empty_prompt_and_unknown_thread_are_rejected():
    app = create_app(engine=FakeEngine())
    async with client_for(app) as c:
        tid = (await c.post("/threads", json={})).json()["id"]
        assert (await c.post(f"/threads/{tid}/turns", json={"prompt": "  "})).status_code == 422
        assert (await c.post("/threads/nope/turns", json={"prompt": "x"})).status_code == 404


async def test_second_turn_on_a_busy_thread_is_409_and_reattach_replays():
    app = create_app(engine=FakeEngine(delay=0.3))
    async with client_for(app) as c:
        tid = (await c.post("/threads", json={})).json()["id"]
        first = asyncio.create_task(c.post(f"/threads/{tid}/turns", json={"prompt": "one"}))
        await asyncio.sleep(0.1)
        assert (await c.post(f"/threads/{tid}/turns", json={"prompt": "two"})).status_code == 409
        assert (await c.delete(f"/threads/{tid}")).status_code == 409
        await first
        replay = await c.get(f"/threads/{tid}/events", params={"from": 1})
        assert [n for n, _ in parse_sse(replay.text)] == ["text", "result"]  # skipped event 0
        assert (await c.get("/threads/nope/events")).status_code == 404
        fresh = (await c.post("/threads", json={})).json()["id"]
        assert (await c.get(f"/threads/{fresh}/events")).status_code == 404  # nothing ran there


async def test_a_turn_survives_the_client_disconnecting():
    engine = FakeEngine(delay=0.2)
    app = create_app(engine=engine)
    async with client_for(app) as c:
        tid = (await c.post("/threads", json={})).json()["id"]
        task = asyncio.create_task(c.post(f"/threads/{tid}/turns", json={"prompt": "x"}))
        await asyncio.sleep(0.05)
        task.cancel()  # the phone went to sleep
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.4)
        replay = await c.get(f"/threads/{tid}/events")
        assert [n for n, _ in parse_sse(replay.text)][-1] == "result"


async def test_stop_calls_the_engine():
    engine = FakeEngine()
    app = create_app(engine=engine)
    async with client_for(app) as c:
        tid = (await c.post("/threads", json={})).json()["id"]
        assert (await c.post(f"/threads/{tid}/stop")).json() == {"stopped": True}
    assert engine.stopped == [tid]


async def test_approval_roundtrip_over_http_unblocks_the_turn():
    outcome = {}

    async def script(options, client):
        outcome["call"] = asyncio.ensure_future(
            options.can_use_tool("mcp__oni__send_email", {"to": ["a@b.c"], "subject": "s", "body": "b"}, ToolPermissionContext(tool_use_id="t"))
        )
        yield AssistantMessage(content=[TextBlock(text="asking")], model="m")
        await outcome["call"]
        yield result()

    threads, approvals, usage = ThreadStore(), ApprovalBroker(timeout_s=10), UsageTracker()
    engine = ClaudeEngine(threads, approvals, usage, client_factory=factory(script))
    app = create_app(engine=engine, threads=threads, approvals=approvals, usage=usage)
    async with client_for(app) as c:
        tid = (await c.post("/threads", json={})).json()["id"]
        turn = asyncio.create_task(c.post(f"/threads/{tid}/turns", json={"prompt": "email him"}))
        pending = []
        for _ in range(50):
            pending = (await c.get("/approvals")).json()
            if pending:
                break
            await asyncio.sleep(0.05)
        assert pending and pending[0]["tool"] == "mcp__oni__send_email"
        assert (await c.post(f"/approvals/{pending[0]['id']}", json={"approved": True})).json()["approved"] is True
        assert (await c.post(f"/approvals/{pending[0]['id']}", json={"approved": True})).status_code == 404
        names = [n for n, _ in parse_sse((await turn).text)]
    assert "approval_request" in names and "approval_resolved" in names and names[-1] == "result"
    assert outcome["call"].result().behavior == "allow"


async def test_media_listing_is_loopback_only():
    app = create_app(engine=FakeEngine())
    async with client_for(app, "http://127.0.0.1") as c:
        assert (await c.get("/media")).status_code == 200
    async with client_for(app, "http://oni.tailnet.example") as c:  # reached through a proxy
        assert (await c.get("/media")).status_code == 403


async def test_a_media_file_is_served_to_this_mac_and_nothing_beside_it_is(tmp_path):
    library = MediaLibrary(get_settings().media_dir)
    picture = library.save_bytes("image", "a tide", "png", b"png bytes", prompt="a tide")
    page = library.save_bytes("other", "a page", "html", b"<script>alert(1)</script>")
    drawing = library.save_bytes("image", "a chart", "svg", b"<svg/>")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    stray = picture.path.with_name("stray.png")  # in the folder, but not something the library made
    stray.write_bytes(b"x")
    link = picture.path.with_name("link.png")
    link.symlink_to(secret)
    link.with_name("link.png.json").write_text("{}")

    app = create_app(engine=FakeEngine())
    async with client_for(app, "http://127.0.0.1") as c:
        shown = await c.get("/media/file", params={"path": str(picture.path)})
        assert (shown.status_code, shown.content, shown.headers["content-type"]) == (200, b"png bytes", "image/png")
        for made in (page, drawing):  # neither may run anything on the API's own origin
            r = await c.get("/media/file", params={"path": str(made.path)})
            assert r.status_code == 200 and "sandbox" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
        assert (await c.get("/media/file", params={"path": str(page.path)})).headers["content-disposition"].startswith("attachment")
        dotted = f"{picture.path.parent}/../../../{secret.name}"
        for bad in (secret, stray, link, picture.path.parent, dotted, "nope", f"{picture.path}.json"):
            assert (await c.get("/media/file", params={"path": str(bad)})).status_code == 404, bad
    async with client_for(app, "http://oni.tailnet.example") as c:
        assert (await c.get("/media/file", params={"path": str(picture.path)})).status_code == 403


async def test_cors_allows_the_local_dashboard_and_refuses_other_origins():
    app = create_app(engine=FakeEngine())
    async with client_for(app) as c:
        ok = await c.get("/health", headers={"origin": "http://localhost:5173"})
        assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
        tauri = await c.get("/health", headers={"origin": "tauri://localhost"})
        assert tauri.headers.get("access-control-allow-origin") == "tauri://localhost"
        evil = await c.get("/health", headers={"origin": "https://evil.example"})
        assert "access-control-allow-origin" not in evil.headers
        pre = await c.options("/threads", headers={"origin": "http://localhost:5173", "access-control-request-method": "POST"})
        assert pre.status_code == 200


async def test_a_strange_page_cannot_press_a_button():
    """A request like these needs no CORS permission, so the browser sends it; the server has to refuse it."""
    app = create_app(engine=FakeEngine())
    async with client_for(app) as c:
        for origin in ("https://evil.example", "http://localhost:3000", "null"):  # also a page some command of Oni's serves here
            assert (await c.post("/spaces/none/untaint", headers={"origin": origin})).status_code == 403, origin
        for origin in ("http://localhost:5173", "tauri://localhost", str(c.base_url).rstrip("/")):
            assert (await c.post("/spaces/none/untaint", headers={"origin": origin})).status_code == 200, origin
        assert (await c.post("/spaces/none/untaint")).status_code == 200  # the terminal, the voice app
        pre = await c.options("/approvals/x", headers={"origin": "http://localhost:3000", "access-control-request-method": "POST"})
        assert "access-control-allow-origin" not in pre.headers


async def test_this_mac_cannot_answer_a_card_the_long_way_round(monkeypatch):
    """Through its own address on the network, or through Tailscale's proxy, a program here would look like the phone."""
    app = create_app(engine=FakeEngine())
    monkeypatch.setattr("oni.local_only._is_this_mac", lambda address: address == "100.64.0.1")
    for peer, code in (("100.64.0.1", 403), ("100.64.0.9", 404), ("127.0.0.1", 404)):  # 404: it was let through, and there is no such card
        transport = httpx.ASGITransport(app=app, client=(peer, 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://mac.tailnet.example") as c:
            assert (await c.post("/approvals/none", json={"approved": True})).status_code == code, peer


def test_only_this_macs_own_addresses_count_as_its_own():
    assert _is_this_mac("127.0.0.1") and not _is_this_mac("192.0.2.1") and not _is_this_mac("testclient") and not _is_this_mac("")

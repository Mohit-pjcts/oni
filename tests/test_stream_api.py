"""The Stream and Spaces API through the real app (fake engine, temp Vault)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from oni.config import get_settings
from oni.engine.base import NEW
from oni.server import create_app
from oni.threads import ThreadStore

from .test_stream import SpaceEngine


@pytest.fixture
def app_and_threads(tmp_path):
    v = get_settings().vault_dir
    for sid, alias in (("MATH9100", "calculus"), ("Lisbon Trip", "Lisbon")):
        (v / sid).mkdir(parents=True)
        (v / sid / "Home.md").write_text(
            f'---\nspace: "{sid}"\nspace_aliases: ["{alias}"]\nspace_files: "{tmp_path / "files" / sid}"\n---\n# {sid}\n')
    (v / "Oni — Trusted Sources.md").write_text("# Oni — Trusted Sources\n\n## Sites\n- moodle.uni.example\n")
    threads = ThreadStore()
    engine = SpaceEngine(threads, delay=0.02)
    return create_app(engine=engine, threads=threads, schedule_jobs=False), threads


def client(app, remote=False):
    transport = httpx.ASGITransport(app=app, client=("203.0.113.9", 5)) if remote else httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://100.64.0.5" if remote else "http://127.0.0.1")


async def wait_idle(c) -> None:
    for _ in range(200):
        spaces = (await c.get("/spaces")).json()
        if not any(s["running"] or s["queued"] for s in spaces["spaces"]) and not spaces["none"]["running"]:
            page = (await c.get("/stream")).json()
            if not page["queued"]:
                return
        await asyncio.sleep(0.02)
    raise AssertionError("never went idle")


async def test_send_page_correct_and_learn(app_and_threads, tmp_path) -> None:
    app, threads = app_and_threads
    async with app.router.lifespan_context(app), client(app) as c:
        listed = (await c.get("/spaces")).json()
        assert [s["id"] for s in listed["spaces"]] == ["Lisbon Trip", "MATH9100"]
        r = await c.post("/stream", json={"text": "calculus: double integrals please"})
        assert r.status_code == 202 and r.json()["space"] == "MATH9100" and r.json()["route"] == "match"
        await wait_idle(c)
        page = (await c.get("/stream")).json()["messages"]
        assert [(m["role"], m["space"]) for m in page] == [("user", "MATH9100"), ("assistant", "MATH9100")]
        assert page[0]["turn_id"] and page[1]["turn_id"] == page[0]["turn_id"]
        assert (await c.get("/stream", params={"space": "Lisbon Trip"})).json()["messages"] == []
        assert len((await c.get("/stream", params={"q": "double"})).json()["messages"]) == 2  # message and reply

        mid = page[0]["id"]
        moved = (await c.patch(f"/stream/{mid}", json={"space": "Lisbon Trip"})).json()
        assert moved["space"] == "Lisbon Trip" and moved["queued"] is False
        assert [m["space"] for m in (await c.get("/stream")).json()["messages"]] == ["Lisbon Trip", "Lisbon Trip"]
        session = threads.open_session("Lisbon Trip")
        assert "double integrals" in session.carryover  # the next turn there gets the moved exchange
        [ex] = (await c.get("/spaces/Lisbon Trip/examples")).json()
        assert ex["source"] == "correction"
        assert (await c.delete(f"/router/examples/{ex['id']}")).status_code == 204
        assert (await c.patch(f"/stream/{mid}", json={"space": "Nope"})).status_code == 404

        r = await c.post("/stream", json={"text": "anything", "space": "MATH9100"})
        assert r.json()["route"] == "pinned"
        await wait_idle(c)
        assert (await c.get("/spaces/MATH9100/examples")).json()[0]["source"] == "pinned"
        assert (await c.post("/stream", json={"text": "x", "space": "Nope"})).status_code == 404
        assert (await c.post("/stream", json={"text": "x", "channel": "fax"})).status_code == 422


async def test_untaint_trust_create_archive(app_and_threads) -> None:
    app, threads = app_and_threads
    async with app.router.lifespan_context(app), client(app) as c:
        s = threads.session_for("MATH9100")
        threads.add_taint(s.id, "fetch_web read https://evil.com")
        assert (await c.get("/spaces")).json()["spaces"][1]["tainted"]
        assert (await c.post("/spaces/MATH9100/untaint")).json() == {"released": 0}
        assert threads.get(s.id).taint_reasons == []

        assert (await c.post("/trusted", json={"kind": "site", "value": "lib.uni.example"})).status_code == 204
        assert "- lib.uni.example" in (get_settings().vault_dir / "Oni — Trusted Sources.md").read_text()
        assert (await c.post("/trusted", json={"kind": "shell", "value": "x"})).status_code == 422

        made = (await c.post("/spaces", json={"name": "Driving Test", "description": "Learning to drive"})).json()
        assert made["id"] == "Driving Test" and "Write-back Log" in str(list(get_settings().vault_dir.rglob("*.md")))
        assert (await c.post("/spaces", json={"name": "driving test"})).status_code == 422
        archived = (await c.patch("/spaces/Driving Test", json={"status": "archived"})).json()
        assert archived["status"] == "archived"
        assert (await c.post("/spaces/decline", json={"name": "Cooking"})).status_code == 204
        assert app.state.router.declined("cooking")


async def test_stream_endpoints_are_loopback_only(app_and_threads) -> None:
    app, _ = app_and_threads
    async with client(app, remote=True) as c:
        for method, path in (("get", "/spaces"), ("get", "/stream"), ("post", "/stream"), ("get", "/stream/events")):
            r = await getattr(c, method)(path, **({"json": {"text": "hi"}} if method == "post" else {}))
            assert r.status_code == 403, path


async def test_events_stream_carries_turn_events(app_and_threads) -> None:
    app, _ = app_and_threads
    async with app.router.lifespan_context(app), client(app) as c:
        q = app.state.stream.watch()
        await c.post("/stream", json={"text": "calculus: hi"})
        seen = []
        for _ in range(100):
            event = await asyncio.wait_for(q.get(), timeout=2)
            seen.append(event["type"])
            if event["type"] == "reply":
                break
        assert seen[0] == "message" and "running" in seen and "turn.result" in seen
        assert json.dumps(seen)


async def test_attachments_reach_the_engine_but_not_the_stream(app_and_threads) -> None:
    app, _ = app_and_threads
    async with app.router.lifespan_context(app), client(app) as c:
        up = (await c.post("/uploads", files={"file": ("notes.txt", b"hello", "text/plain")})).json()
        await c.post("/stream", json={"text": "calculus: read this", "attachments": [up["path"], "/etc/passwd"]})
        await wait_idle(c)
        engine = app.state.turns.engine
        assert up["path"] in engine.requests[-1].prompt and "/etc/passwd" not in engine.requests[-1].prompt
        assert (await c.get("/stream")).json()["messages"][0]["content"] == "calculus: read this"


async def test_warming_up_a_space_reaches_the_engine_as_its_next_message_would(app_and_threads, tmp_path) -> None:
    app, threads = app_and_threads
    asked = []

    async def ready(request):
        asked.append(request)
        return True

    app.state.turns.engine.warm = ready
    async with app.router.lifespan_context(app), client(app) as c:
        assert (await c.post("/stream/warm", params={"space": "MATH9100"})).json() == {"warm": False}
        assert not list(tmp_path.rglob("Oni")) and not asked  # its folder is made by its first message, never by a guess
        await c.post("/stream", json={"text": "calculus: double integrals please"})
        await wait_idle(c)
        assert (await c.post("/stream/warm", params={"space": "MATH9100"})).json() == {"warm": True}
        turn = app.state.turns.engine.requests[0]
        threads.close_session(turn.thread_id)
        assert (await c.post("/stream/warm", params={"space": "MATH9100"})).json() == {"warm": True}
        new = asked.pop()
        assert (new.thread_id, new.space, new.cwd) == (NEW, turn.space, turn.cwd) and threads.open_session("MATH9100") is None
        assert [(r.thread_id, r.space, r.cwd, r.model) for r in asked] == [(turn.thread_id, turn.space, turn.cwd, turn.model)]
        assert (await c.post("/stream/warm")).json() == {"warm": True}
        assert (asked[-1].thread_id, asked[-1].space, asked[-1].cwd) == (NEW, None, None)


async def test_a_draft_says_which_space_to_get_ready_and_leaves_no_trace(app_and_threads, tmp_path) -> None:
    app, threads = app_and_threads
    asked = []

    async def ready(request):
        asked.append((request.thread_id, request.space, request.prompt))
        return True

    app.state.turns.engine.warm = ready
    (tmp_path / "files" / "Lisbon Trip" / "Oni").mkdir(parents=True)
    async with app.router.lifespan_context(app), client(app) as c:
        before = threads.last_user_message(), len(threads.list())
        for text in ("what about", "what about lisbon in", " "):
            assert (await c.post("/stream/warm", json={"text": text})).status_code == 200
        assert asked == [(NEW, None, ""), (NEW, "Lisbon Trip", ""), (NEW, None, "")]
        assert (threads.last_user_message(), len(threads.list())) == before and (await c.get("/stream")).json()["messages"] == []
        assert (await c.get("/spaces/Lisbon Trip/examples")).json() == []

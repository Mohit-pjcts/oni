import asyncio

import httpx

from oni.events import Event
from oni.server import create_app
from oni.trace_store import MAX_FIELD, TraceStore

from .test_server import FakeEngine


class ToolEngine(FakeEngine):
    """Emits a tool call with a big input, a failing second tool, a taint and a result."""

    async def run_turn(self, request):
        yield Event("turn_started", {"thread_id": request.thread_id})
        yield Event("thinking", {"text": "secret reasoning"})
        yield Event("tool_use", {"id": "t1", "name": "search_vault", "input": {"query": "x" * 9000}, "agent": "main"})
        await asyncio.sleep(0.02)
        yield Event("tool_result", {"id": "t1", "ok": True, "preview": "3 results"})
        yield Event("tool_use", {"id": "t2", "name": "send_email", "input": {"to": "a@b.c"}})
        yield Event("tool_result", {"id": "t2", "ok": False, "preview": "refused"})
        yield Event("taint", {"tool": "WebFetch", "reason": "untrusted page"})
        yield Event("usage", {"five_hour": 0.1})
        yield Event("result", {"text": "done", "is_error": False, "cost_usd": 0.01, "turns": 2})


def test_store_summarises_joins_results_and_clips(tmp_path):
    s = TraceStore(tmp_path / "t.sqlite")
    tid = s.new_turn_id()
    s.record_prompt(tid, "th1", "find x")
    for e in [Event("tool_use", {"id": "1", "name": "n", "input": {"q": "y" * (MAX_FIELD + 50)}}, ts=10.0),
              Event("tool_result", {"id": "1", "ok": False, "preview": "boom"}, ts=10.5),
              Event("thinking", {"text": "hidden"}, ts=10.6), Event("usage", {}, ts=10.7),
              Event("result", {"text": "ok", "cost_usd": 0.5}, ts=11.0)]:
        s.record(tid, "th1", e)
    t = s.turn(tid)
    assert [x["type"] for x in t["steps"]] == ["prompt", "tool_use", "result"]  # no thinking/usage, result folded in
    use = t["steps"][1]
    assert use["result"]["took_s"] == 0.5 and use["result"]["ok"] is False
    assert len(use["data"]["input"]["q"]) < MAX_FIELD + 40 and "chars]" in use["data"]["input"]["q"]
    assert t["summary"]["tools"] == 1 and t["summary"]["tool_errors"] == 1 and t["summary"]["prompt"] == "find x"
    assert t["summary"]["cost_usd"] == 0.5 and t["summary"]["status"] == "ok"
    assert s.turn("nope") is None


async def test_history_endpoints_record_a_real_turn_and_are_loopback_only(tmp_path):
    app = create_app(engine=ToolEngine(), schedule_jobs=False, trace=TraceStore(tmp_path / "t.sqlite"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        th = (await c.post("/threads", json={"title": "Research"})).json()
        r = await c.post(f"/threads/{th['id']}/turns", json={"prompt": "look it up"})
        assert r.status_code == 200
        await asyncio.sleep(0.2)
        [turn] = (await c.get("/history/turns")).json()
        assert turn["thread_title"] == "Research" and turn["tools"] == 2 and turn["tool_errors"] == 1
        assert turn["tainted"] is True and turn["status"] == "ok" and turn["prompt"] == "look it up"
        full = (await c.get(f"/history/trace/{turn['turn_id']}")).json()
        names = [s["data"].get("name") for s in full["steps"] if s["type"] == "tool_use"]
        assert names == ["search_vault", "send_email"]
        assert (await c.get("/history/trace/missing")).status_code == 404
        assert (await c.get("/history/turns", params={"thread_id": "other"})).json() == []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://100.64.0.5") as c:
        assert (await c.get("/history/turns")).status_code == 403  # tailnet Host: no full tool I/O

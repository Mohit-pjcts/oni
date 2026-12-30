"""The Stream scheduler: routing, queueing per Space, the concurrency cap, rollover, Working Log."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

import pytest

from oni import working_log
from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.events import Event
from oni.spaces import NO_SPACE, SpaceRegistry
from oni.stream import Route, SpaceStream
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker


class SpaceEngine:
    """Records what each turn saw; replies, and reports a context size per turn."""

    name = "fake"

    def __init__(self, threads: ThreadStore, delay: float = 0.05, tokens: list[int] | None = None) -> None:
        self.threads, self.delay = threads, delay
        self.requests: list[TurnRequest] = []
        self.active = 0
        self.peak = 0
        self.tokens = tokens or []

    async def run_turn(self, request: TurnRequest):
        self.requests.append(request)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            yield Event("turn_started", {"thread_id": request.thread_id})
            await asyncio.sleep(self.delay)
            if self.tokens:
                self.threads.set_context_tokens(request.thread_id, self.tokens.pop(0))
            self.threads.append(request.thread_id, "assistant", f"re: {request.prompt}", engine="fake",
                                reply_to=request.user_message_id, channel=request.channel, turn_id=request.turn_id)
            yield Event("result", {"text": f"re: {request.prompt}", "is_error": False})
        finally:
            self.active -= 1

    async def stop(self, thread_id):
        return True


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    v = get_settings().vault_dir
    for sid in ("MATH9100", "COMP9110", "Oni", "Lisbon"):
        (v / "Spaces").mkdir(parents=True, exist_ok=True)
        (v / "Spaces" / f"{sid}.md").write_text(
            f'---\nspace: "{sid}"\nspace_description: "about {sid}"\nspace_files: "{tmp_path / "files" / sid}"\n---\n# {sid}\n')
    return v


def make(vault: Path, engine_delay: float = 0.05, tokens=None, router=None, ask=None, **kw):
    threads = ThreadStore()
    engine = SpaceEngine(threads, engine_delay, tokens)
    turns = TurnManager(engine)
    spaces = SpaceRegistry(vault)

    async def by_prefix(text, pinned):
        if pinned:
            return Route(pinned, "pinned")
        head = text.split(":")[0]
        return Route(head, "match") if spaces.get(head) else Route(NO_SPACE, "none")

    stream = SpaceStream(threads, turns, spaces, UsageTracker(), get_settings(), router=router or by_prefix, ask=ask, **kw)
    return stream, engine, threads


async def drain(stream: SpaceStream) -> None:
    for _ in range(400):
        if not stream.busy_spaces():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("stream did not drain")


async def test_messages_route_record_and_reply(vault: Path, tmp_path: Path) -> None:
    stream, engine, threads = make(vault)
    q = stream.watch()
    r = await stream.submit("MATH9100: help with eigenvalues", channel="talk")
    assert r["space"] == "MATH9100" and r["route"] == "match" and r["position"] == 0
    await drain(stream)
    [req] = engine.requests
    assert req.space == "MATH9100" and req.cwd == str(tmp_path / "files" / "MATH9100" / "Oni")
    assert Path(req.cwd).is_dir() and req.channel == "talk" and req.user_recorded
    assert "You are in the Space **MATH9100**" in req.preamble
    rows = threads.stream()
    assert [(m["role"], m["space"]) for m in rows] == [("user", "MATH9100"), ("assistant", "MATH9100")]
    assert rows[1]["reply_to"] == rows[0]["id"]
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    types = [e["type"] for e in events]
    assert types[0] == "message" and "running" in types and types[-1] == "reply"
    assert events[-1]["data"]["engine"] == "fake"  # the page says who answered without asking again


async def test_unknown_pinned_space_is_rejected(vault: Path) -> None:
    stream, _, _ = make(vault)
    with pytest.raises(KeyError):
        await stream.submit("hi", pinned="Nope")
    with pytest.raises(ValueError):
        await stream.submit("   ")


async def test_parallel_across_spaces_queued_within_and_capped(vault: Path) -> None:
    stream, engine, _ = make(vault, engine_delay=0.15, max_concurrent=3)
    first = await stream.submit("MATH9100: one")
    second = await stream.submit("MATH9100: two")
    third = await stream.submit("MATH9100: three")
    assert (first["position"], second["position"], third["position"]) == (0, 1, 2)
    for sid in ("COMP9110", "Oni", "Lisbon"):
        await stream.submit(f"{sid}: go")
    await asyncio.sleep(0.05)
    assert engine.active == 3  # four Spaces have work, the cap holds it to three
    await drain(stream)
    assert engine.peak == 3
    math = [r.prompt for r in engine.requests if r.space == "MATH9100"]
    assert math == ["MATH9100: one", "MATH9100: two", "MATH9100: three"]  # in order, one at a time


async def test_session_resumes_then_rolls_over_with_a_preamble(vault: Path) -> None:
    logged: list[str] = []

    async def fake_ask(system, prompt):
        logged.append(prompt)
        return json.dumps({"now": "- working on eigenvalues", "log": "Went through eigenvalues."})

    stream, engine, threads = make(vault, tokens=[30_000, 41_000, 52_000, 30_000], ask=fake_ask, rollover_tokens=20_000)
    await stream.submit("MATH9100: a")
    await drain(stream)
    session = threads.open_session("MATH9100")
    threads.set_session(session.id, "fake", "sdk-1")  # the engine would store its resumable session id
    await stream.submit("MATH9100: b")
    await drain(stream)
    assert threads.open_session("MATH9100").id == session.id  # +11k: still under the budget
    await stream.submit("MATH9100: c")
    await drain(stream)
    await asyncio.sleep(0.05)
    assert threads.open_session("MATH9100") is None  # +22k: rolled over after the turn
    space = SpaceRegistry(vault).get("MATH9100")
    note = (vault / space.working_log).read_text()
    assert "## Now\n\n- working on eigenvalues" in note and "Went through eigenvalues." in note
    assert "oni: true" in note and "space:" not in note  # a Working Log never registers as a Space
    assert "MOHIT: MATH9100: c" in logged[0]

    await stream.submit("MATH9100: d")
    await drain(stream)
    fresh = engine.requests[-1]
    assert fresh.thread_id != session.id and fresh.preamble
    assert "- working on eigenvalues" in fresh.preamble  # Working Log Now
    assert "Mohit: MATH9100: c" in fresh.preamble and "MATH9100: d" not in fresh.preamble
    # Always there, for an engine that has to take over (Claude ignores it on resume), but the session's own transcript is not in it.
    assert "about MATH9100" in engine.requests[1].preamble and "MATH9100: a" not in engine.requests[1].preamble


async def test_queued_message_can_be_refiled_running_one_cannot(vault: Path) -> None:
    stream, engine, threads = make(vault, engine_delay=0.2)
    a = await stream.submit("MATH9100: running")
    b = await stream.submit("MATH9100: actually about trips")
    await asyncio.sleep(0.05)
    assert not stream.requeue(a["message_id"], "Lisbon")
    assert stream.requeue(b["message_id"], "Lisbon")
    await drain(stream)
    assert {r.prompt: r.space for r in engine.requests} == {"MATH9100: running": "MATH9100",
                                                           "MATH9100: actually about trips": "Lisbon"}
    assert [m["space"] for m in threads.stream() if m["id"] == b["message_id"]] == ["Lisbon"]


async def test_background_job_approvals_surface_in_the_stream(vault: Path) -> None:
    stream, _, threads = make(vault)
    q = stream.watch()
    job = threads.create("Daily brief", kind="brief")
    stream._relay_one(job.id, Event("approval_request", {"id": "a1", "tool": "send_email"}))
    stream._relay_one(job.id, Event("text", {"text": "hidden"}))
    events = [q.get_nowait() for _ in range(q.qsize())]
    assert [e["type"] for e in events] == ["job_approval"] and events[0]["data"]["job"] == "Daily brief"


async def test_idle_sessions_get_logged_once(vault: Path) -> None:
    calls = []

    async def fake_ask(system, prompt):
        calls.append(prompt)
        return json.dumps({"now": "- x", "log": "y"})

    stream, _, threads = make(vault, ask=fake_ask)
    await stream.submit("Oni: build spaces")
    await drain(stream)
    session = threads.open_session("Oni")
    threads._conn.execute("UPDATE threads SET updated_at=updated_at-3*3600 WHERE id=?", (session.id,))
    await stream.log_idle_sessions()
    await stream.log_idle_sessions()
    assert len(calls) == 1 and working_log.read_now(vault, SpaceRegistry(vault).get("Oni")) == "- x"


async def test_general_conversation_has_a_working_log_of_its_own(vault: Path) -> None:
    asked: list[tuple[str, str]] = []

    async def fake_ask(system, prompt):
        asked.append((system, prompt))
        return json.dumps({"now": f"- item {len(asked)}", "log": f"Line {len(asked)}."})

    (vault / "System").mkdir(exist_ok=True)
    (vault / "System/Guide.md").write_text("# Guide\n")
    (vault / "Subjects").mkdir(exist_ok=True)
    stream, engine, threads = make(vault, tokens=[30_000, 51_000, 30_000], ask=fake_ask, rollover_tokens=20_000)
    old = threads.session_for("none")  # one from before general conversation had a log
    threads.append(old.id, "user", "remind me about the visa")
    threads.close_session(old.id)
    threads._conn.execute("UPDATE threads SET updated_at=? WHERE id=?", (datetime(2026, 12, 3, 12).timestamp(), old.id))
    q = stream.watch()
    await stream.log_idle_sessions()
    await stream.log_idle_sessions()
    note = vault / "System/General — Working Log.md"
    assert len(asked) == 1 and "2026-12-03: Line 1." in note.read_text()  # dated when it was said, not when it was logged
    assert "belongs to no topic" in asked[0][0] and "[[" not in note.read_text()
    assert [(e["type"], e["space"]) for e in [q.get_nowait() for _ in range(q.qsize())]] == [("working_log", "none")]

    for text in ("hello", "and then"):
        await stream.submit(text)
        await drain(stream)
    await asyncio.sleep(0.05)
    assert threads.open_session("none") is None and "- item 1" in asked[1][1]  # full: closed, and the log goes on from the last one
    await stream.submit("next day")
    await drain(stream)
    assert "Working Log, Now:\n- item 2" in engine.requests[-1].preamble
    assert SpaceRegistry(vault).get("General") is None  # not a Space: nothing can be filed there

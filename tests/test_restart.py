"""What a restart does to messages and tasks: nothing is lost silently, nothing that may have acted runs twice."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import datetime

import httpx
import pytest
from claude_agent_sdk import AssistantMessage, TextBlock

from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.engine.claude import ClaudeEngine
from oni.events import Event
from oni.scheduled_tasks import TaskStore
from oni.scheduler import HKT
from oni.server import create_app, own_data_dir
from oni.spaces import SpaceRegistry
from oni.stream import Outcome, SpaceStream
from oni.threads import ThreadStore
from oni.trace_store import TraceStore
from oni.turns import TurnManager
from oni.usage import UsageTracker
from oni.vault.embed import NullEmbedder

from .fakes import factory, result
from .test_outage import LOGIN_TEXT, Phone, login_failure


class Engine:
    """Replies like the real one; a prompt containing "hang" calls a tool and then never ends."""

    name = "fake"

    def __init__(self, threads: ThreadStore) -> None:
        self.threads, self.requests = threads, []
        self.release: dict[str, asyncio.Event] = {}

    async def run_turn(self, request):
        self.requests.append(request)
        yield Event("turn_started", {"thread_id": request.thread_id})
        if "hang" in request.prompt:
            yield Event("tool_use", {"id": "1", "name": "mcp__oni__send_imessage", "input": {}, "agent": None})
            yield Event("tool_use", {"id": "2", "name": "mcp__oni__search_vault", "input": {}, "agent": None})
            yield Event("tool_use", {"id": "3", "name": "mcp__oni__search_vault", "input": {}, "agent": None})
            gate = self.release[request.thread_id] = asyncio.Event()
            await gate.wait()
            yield Event("error", {"message": "stopped", "kind": "cancelled"})
            return
        if "break" in request.prompt:
            yield Event("error", {"message": "boom", "kind": "engine"})
            return
        self.threads.append(request.thread_id, "assistant", "re: " + request.prompt, reply_to=request.user_message_id)
        yield Event("result", {"text": "ok", "is_error": False})

    async def stop(self, thread_id):
        if thread_id not in self.release:
            return False
        self.release[thread_id].set()
        return True


def make(phone: Phone | None = None):
    """One server process's worth of Stream over the shared database files."""
    threads = ThreadStore()
    engine = Engine(threads)
    stream = SpaceStream(threads, TurnManager(engine, TraceStore()), SpaceRegistry(get_settings().vault_dir), UsageTracker(),
                         get_settings(), notifier=phone or Phone())
    return stream, engine, threads


async def until(check, tries: int = 300):
    for _ in range(tries):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


def raw(message_id: int) -> dict:
    db = sqlite3.connect(get_settings().data_dir / "threads.sqlite")
    db.row_factory = sqlite3.Row
    return dict(db.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone())


# ---- states while running -----------------------------------------------------------------------------


async def test_a_message_goes_through_its_states_on_disk() -> None:
    stream, engine, threads = make()
    a = (await stream.submit("hang on", prompt="hang on, hinted", model="haiku"))["message_id"]
    b = (await stream.submit("fine"))["message_id"]
    c = (await stream.submit("break"))["message_id"]
    assert raw(a)["state"] == "queued" and raw(a)["run_prompt"] == "hang on, hinted" and raw(a)["run_model"] == "haiku"
    await until(lambda: raw(a)["state"] == "running" and engine.release)
    assert raw(a)["turn_id"] == engine.requests[0].turn_id and raw(b)["state"] == "queued"
    assert await stream.stop("none")
    await until(lambda: not stream.busy_spaces())
    assert [raw(m)["state"] for m in (a, b, c)] == ["stopped", "done", "failed"]
    assert raw(a)["run_prompt"] is None and raw(a)["run_model"] is None
    assert all("run_prompt" not in row and "run_model" not in row for row in threads.stream())
    assert [row["state"] for row in threads.stream() if row["role"] == "user"] == ["stopped", "done", "failed"]


async def test_followers_learn_how_their_own_message_ended() -> None:
    stream, engine, _ = make()
    loop = asyncio.get_running_loop()
    ended = [loop.create_future() for _ in range(4)]
    ids = [(await stream.submit(text, finished=f))["message_id"] for text, f in zip(("hang", "fine", "break", "dropped"), ended, strict=True)]
    assert stream.cancel_queued(ids[3])
    await until(lambda: engine.release)
    await stream.stop("none")
    outcomes = await asyncio.wait_for(asyncio.gather(*ended), 5)
    assert [o.status for o in outcomes] == ["stopped", "done", "failed", "cancelled"]
    assert outcomes[2].reason == "boom" and outcomes[0].tools[0] == "mcp__oni__send_imessage"


async def test_a_stop_that_interrupted_nothing_does_not_relabel_a_turn_that_succeeded() -> None:
    stream, engine, _ = make()
    engine.stop = lambda t: asyncio.sleep(0, False)
    mid = (await stream.submit("fine"))["message_id"]
    await until(lambda: raw(mid)["state"] != "queued" or not stream.busy_spaces())
    await stream.turns.stop(stream.threads.open_session("none").id)
    await until(lambda: not stream.busy_spaces())
    assert raw(mid)["state"] == "done"


# ---- recovery -------------------------------------------------------------------------------------------


async def crash_with(*texts: str, channel: str = "dashboard") -> list[int]:
    """Submit, let the first one get into its turn, then vanish without any cleanup reaching the disk."""
    stream, engine, _ = make()
    ids = [(await stream.submit(t, channel=channel, prompt=t + " (hint)"))["message_id"] for t in texts]
    await until(lambda: engine.release)
    await stream.close()
    await stream.turns.shutdown()
    return ids


async def test_restart_reports_the_cut_off_turn_and_runs_what_was_waiting() -> None:
    a, b, c = await crash_with("hang: message Priya", "second", "third")
    assert [raw(m)["state"] for m in (a, b, c)] == ["running", "queued", "queued"]  # a graceful stop looks like a crash
    phone = Phone()
    stream, engine, threads = make(phone)
    assert await stream.recover() == 1
    await until(lambda: not stream.busy_spaces())
    assert [r.prompt for r in engine.requests] == ["second (hint)", "third (hint)"]  # in order, and never the first one
    assert [raw(m)["state"] for m in (a, b, c)] == ["interrupted", "done", "done"]
    reply = threads.reply_of(a).content
    assert "restarted" in reply and "send_imessage, search_vault (2 times)" in reply
    await until(lambda: phone.sent)
    assert len(phone.sent) == 1 and "a message" in phone.sent[0] and "Priya" not in phone.sent[0]
    phone2 = Phone()
    stream, engine, threads = make(phone2)
    assert await stream.recover() == 0 and engine.requests == [] and len([m for m in threads.stream() if m["reply_to"] == a]) == 1


async def test_stale_and_non_dashboard_queued_messages_are_reported_not_run() -> None:
    ids = await crash_with("hang", "from the phone", channel="phone")
    stream, engine, threads = make()
    assert await stream.recover() == 2
    assert raw(ids[1])["state"] == "interrupted" and "nothing was done" in threads.reply_of(ids[1]).content
    ids = await crash_with("hang", "old question")
    stream, engine, threads = make()
    assert await stream.recover(now=time.time() + 31 * 60) == 2
    assert engine.requests == [] and raw(ids[1])["state"] == "interrupted"


async def test_a_running_message_whose_reply_was_stored_is_done() -> None:
    [a] = await crash_with("hang")
    threads = ThreadStore()
    threads.append(threads.message(a).thread_id, "assistant", "all sent", reply_to=a)
    phone = Phone()
    stream, _, _ = make(phone)
    assert await stream.recover() == 0 and raw(a)["state"] == "done"
    await asyncio.sleep(0.05)
    assert phone.sent == []


async def test_a_cancelled_or_moved_queued_message_survives_a_restart_correctly() -> None:
    stream, engine, _ = make()
    vault = get_settings().vault_dir
    vault.mkdir(parents=True, exist_ok=True)
    (vault / "Trips.md").write_text('---\nspace: "Trips"\n---\n# Trips\n')
    stream.spaces = SpaceRegistry(vault)
    await stream.submit("hang")
    gone, moved = [(await stream.submit(t))["message_id"] for t in ("never mind", "book the ferry")]
    await until(lambda: engine.release)
    stream._sem = asyncio.Semaphore(0)  # nothing else gets a slot before the crash
    assert stream.cancel_queued(gone) and stream.requeue(moved, "Trips")
    await stream.close()
    await stream.turns.shutdown()
    stream, engine, _ = make()
    await stream.recover()
    await until(lambda: not stream.busy_spaces())
    assert [(r.prompt, r.space) for r in engine.requests] == [("book the ferry", "Trips")]
    assert raw(gone)["state"] == "stopped"


async def test_recovery_leaves_this_processes_own_messages_alone() -> None:
    stream, engine, _ = make()
    a = (await stream.submit("hang"))["message_id"]
    await until(lambda: engine.release)
    assert await stream.recover() == 0 and raw(a)["state"] == "running"
    await stream.close()
    await stream.turns.shutdown()


async def test_scheduled_messages_are_not_reported_a_second_time() -> None:
    [a] = await crash_with("hang", channel="scheduled")
    phone = Phone()
    stream, _, _ = make(phone)
    assert await stream.recover() == 1 and raw(a)["state"] == "interrupted"
    await asyncio.sleep(0.05)
    assert phone.sent == []


async def test_shutdown_does_not_resolve_a_follower() -> None:
    stream, engine, _ = make()
    finished: asyncio.Future[Outcome] = asyncio.get_running_loop().create_future()
    await stream.submit("hang", finished=finished)
    await until(lambda: engine.release)
    await stream.close()
    await stream.turns.shutdown()
    assert not finished.done()


# ---- old databases ----------------------------------------------------------------------------------------


def test_an_older_threads_database_migrates_and_keeps_its_rows(tmp_path) -> None:
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT 'New thread', project_id TEXT,
            engine TEXT NOT NULL DEFAULT 'claude', session_id TEXT, kind TEXT NOT NULL DEFAULT 'chat',
            created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')), content TEXT NOT NULL, engine TEXT, created_at REAL NOT NULL);
        INSERT INTO threads VALUES ('t1', 'Old', 'none', 'claude', 's', 'space', 1, 2);
        INSERT INTO messages(thread_id, role, content, created_at) VALUES ('t1', 'user', 'hello', 1);
    """)
    db.commit()
    db.close()
    first, second = ThreadStore(path), ThreadStore(path)  # the server and oni-tools
    [row] = second.stream()
    assert row["content"] == "hello" and row["state"] is None and first.unfinished() == []
    assert first.messages("t1")[0].content == "hello"


def test_two_processes_migrating_at_once_do_not_break_each_other(tmp_path) -> None:
    from oni.db import connect

    a, b = connect(tmp_path / "x.sqlite"), connect(tmp_path / "x.sqlite")
    a.execute("CREATE TABLE t (id INTEGER)")
    real = b.execute

    def raced(sql, params=()):
        rows = real(sql, params)
        if sql.startswith("PRAGMA table_info"):
            a.add_columns("t", {"extra": "TEXT"})  # the other process gets there first
        return rows

    b.execute = raced
    b.add_columns("t", {"extra": "TEXT"})
    assert [r["name"] for r in real("PRAGMA table_info(t)").fetchall()] == ["id", "extra"]


# ---- the whole app ----------------------------------------------------------------------------------------


def app_with(script, phone: Phone, **kw):
    threads, usage = ThreadStore(), UsageTracker()
    approvals = ApprovalBroker()
    engine = ClaudeEngine(threads, approvals, usage, client_factory=factory(script))
    kw.setdefault("router_embedder", NullEmbedder())
    return create_app(engine=engine, threads=threads, approvals=approvals, usage=usage, notifier=phone, **kw)


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")


async def test_health_degrades_during_an_outage_and_recovers() -> None:
    phone = Phone()
    app = app_with(login_failure, phone, schedule_jobs=False)
    async with app.router.lifespan_context(app), client(app) as c:
        h = (await c.get("/health")).json()
        assert h["status"] == "ok" and h["outage"] is None and h["defer_background"] is False
        for _ in range(3):
            await c.post("/stream", json={"text": "hi"})
        await until(lambda: not app.state.stream.busy_spaces())
        h = (await c.get("/health")).json()
        assert h["status"] == "degraded" and h["outage"]["kind"] == "login" and h["outage"]["message"] == LOGIN_TEXT
        assert h["defer_background"] is True and {"engine", "active_turns", "usage"} <= h.keys()
        await app.state.outage.tick()
        app.state.outage.succeeded()
        await app.state.outage.tick()
        h = (await c.get("/health")).json()
        assert h["status"] == "ok" and h["outage"] is None and len(phone.sent) == 2


async def test_shutdown_and_restart_of_the_app_reports_messages_and_tasks_once_each() -> None:
    async def hang(options, client):
        yield AssistantMessage(content=[TextBlock(text="working")], model="m")
        await asyncio.sleep(60)
        yield result()

    first = Phone()
    app = app_with(hang, first, schedule_jobs=False)
    now = time.time()
    async with app.router.lifespan_context(app), client(app) as c:
        await c.post("/stream", json={"text": "hi"})
        store = TaskStore()
        task = store.add("water the plants", datetime.fromtimestamp(now + 60, HKT), now=now)
        assert await app.state.task_runner.run_due(datetime.fromtimestamp(now + 61, HKT)) == [task.id]
        await until(lambda: len([m for m in app.state.threads.stream() if m["state"] == "running"]) == 1)
        assert store.get(task.id).status == "running"
    assert store.get(task.id).status == "running"  # nothing is called done or failed on the way down
    second = Phone()
    app = app_with(hang, second, schedule_jobs=False)
    async with app.router.lifespan_context(app):
        assert {m["state"] for m in app.state.threads.stream() if m["role"] == "user"} == {"interrupted"}
        assert store.get(task.id).status == "failed"
        await app.state.task_runner.run_due()
        await until(lambda: len(second.sent) == 2)
    assert first.sent == []
    assert sum("water the plants" in t for t in second.sent) == 1 and sum("did not finish a message" in t for t in second.sent) == 1


async def test_a_second_server_on_the_same_data_leaves_the_first_ones_work_alone() -> None:
    lock = own_data_dir(get_settings())
    assert lock and own_data_dir(get_settings()) is None
    stream, engine, _ = make()
    mid = (await stream.submit("hang"))["message_id"]
    await until(lambda: engine.release)
    app = app_with(login_failure, Phone(), schedule_jobs=True)
    async with app.router.lifespan_context(app):
        assert raw(mid)["state"] == "running"
    lock.close()
    app = app_with(login_failure, Phone(), schedule_jobs=False)
    async with app.router.lifespan_context(app):
        assert raw(mid)["state"] == "interrupted"
    await stream.close()
    await stream.turns.shutdown()


@pytest.mark.parametrize("path", ["/stream", "/threads/{tid}/messages"])
async def test_no_endpoint_returns_the_engine_prompt(path) -> None:
    app = app_with(login_failure, Phone(), schedule_jobs=False)
    async with client(app) as c:
        stream = app.state.stream
        stream._sem = asyncio.Semaphore(0)
        await stream.submit("hello", prompt="hello SECRET-HINT")
        tid = app.state.threads.open_session("none").id
        body = (await c.get(path.format(tid=tid))).text
        assert "hello" in body and "SECRET-HINT" not in body and "run_prompt" not in body
        await stream.close()

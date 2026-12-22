"""The demo stack: invented data and scripted turns behind the real server, repeatable, and sealed off from the real world."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/demo_stack.py"
NOW = 1_794_900_000.0  # a Tuesday afternoon in Hong Kong; any fixed moment will do


@pytest.fixture
def demo(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("demo_stack", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "demo_stack", module)  # dataclasses look their module up
    spec.loader.exec_module(module)
    for key, value in dict(os.environ).items():
        monkeypatch.setenv(key, value)  # so everything configure() sets is undone after the test
    for key in (*module.BLANK, "CODEX_HOME", "STAGE_RUNS_DIR", "ONI_DASHBOARD_DIR", "ONI_FAILOVER", "ONI_SERVER_HOST", "ONI_SERVER_PORT", "ONI_TOOLS_PORT"):
        monkeypatch.setenv(key, os.environ.get(key, ""))
    module.configure(tmp_path, 8890)
    monkeypatch.setattr("oni.quick.query", module._quick)
    return module


def client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")


async def until(test, seconds: float = 5.0):
    for _ in range(int(seconds / 0.02)):
        if found := test():
            return found
        await asyncio.sleep(0.02)
    raise AssertionError("it never happened")


def everything(module, root: Path, scenario: str = "normal") -> dict[str, str]:
    """Seed under ``root`` and return every table and file as text, without the parts that name the folder."""
    module.configure(root, 8890)
    app = module.build_demo(scenario, now=NOW)
    messages = [(m.role, m.content, m.created_at, m.state, m.turn_id, space) for m, space in _stream(app)]
    traces = [app.state.turns.trace.events(m[4]) for m in messages if m[0] == "user" and m[4]] if hasattr(app.state.turns.trace, "events") else []
    files = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes().replace(str(root).encode(), b"")).hexdigest()
             for p in sorted((root / "Documents").rglob("*")) if p.is_file()}
    return {"messages": repr(messages), "traces": repr(traces), "files": repr(files)}


def _stream(app):
    rows = app.state.threads._conn.execute("SELECT m.id, t.project_id AS space FROM messages m JOIN threads t ON t.id=m.thread_id ORDER BY m.id").fetchall()
    return [(app.state.threads.message(r["id"]), r["space"]) for r in rows]


def test_the_same_moment_gives_the_same_content(demo, tmp_path):
    assert everything(demo, tmp_path / "a") == everything(demo, tmp_path / "b")


async def test_normal_fills_every_tab(demo):
    app = demo.build_demo("normal", now=NOW)
    async with client(app) as http:
        async def get(path: str):
            response = await http.get(path)
            assert response.status_code == 200, (path, response.text)
            return response.json()

        graph, board, limits = await get("/vault/graph"), await get("/board"), await get("/cost")
        assert len(graph["nodes"]) >= 110 and len(graph["links"]) >= 250
        assert {t["column"] for t in (board if isinstance(board, list) else board["tasks"])} == {"todo", "in-progress", "in-review", "done"}
        assert limits["runpod"]["spent"] == pytest.approx(6.19) and limits["claude"]["five_hour"] == 0.34
        assert (await get("/health"))["status"] == "ok"
    messages = _stream(app)
    asked = [m for m, _ in messages if m.role == "user"]
    assert {m.channel for m in asked} == {"dashboard", "talk", "cli", "phone", "scheduled"}
    assert {m.state for m in asked} == {"done", "failed", "interrupted"}
    assert len({space for _, space in messages}) >= 10 and len(app.state.spaces.list()) >= 11
    replies = "\n".join(m.content for m, _ in messages if m.role == "assistant")
    assert "```python" in replies and "|---" in replies and "\n- " in replies
    assert not app.state.threads.unfinished()  # or the server's restart recovery would rewrite the history


async def test_empty_is_a_first_run(demo):
    app = demo.build_demo("empty", now=NOW)
    async with client(app) as http:
        assert (await http.get("/vault/graph")).json()["nodes"] == []
    assert _stream(app) == [] and app.state.spaces.list() == []


async def test_error_is_an_outage(demo):
    app = demo.build_demo("error", now=NOW)
    async with client(app) as http:
        health = (await http.get("/health")).json()
        assert health["status"] == "degraded" and health["outage"]["kind"] == "login"
        assert "error" in (await http.get("/cost")).json()["elevenlabs"]


@pytest.mark.parametrize(("scenario", "answers", "why"), [("codex", "codex", "login"), ("limit", "codex", "rate_limit"), ("neither", "claude", "login")])
async def test_claude_is_out_and_oni_says_who_answers(demo, scenario, answers, why):
    app = demo.build_demo(scenario, speed=500, now=NOW)
    async with app.router.lifespan_context(app), client(app) as http:
        health = (await http.get("/health")).json()
        assert (health["answering"], health["claude_blocked"]) == (answers, why)
        assert (health["codex"]["back_at"] is not None) == (scenario == "neither")
        sent = await app.state.stream.submit("what do my notes say")
        await until(lambda: app.state.threads.message(sent["message_id"]).state in ("done", "failed"))
        assert app.state.threads.message(sent["message_id"]).state == ("failed" if scenario == "neither" else "done")


@pytest.mark.parametrize(("text", "why"), [("Use up the limit", "rate_limit"), ("Sign Claude out", "login")])
async def test_claude_stops_half_way_codex_finishes_and_claude_comes_back(demo, text, why):
    app = demo.build_demo("normal", speed=500, now=NOW)
    async with app.router.lifespan_context(app), client(app) as http:
        async def ask(words: str) -> list[str]:
            live = app.state.stream.watch()
            await app.state.stream.submit(words)
            seen = []
            while not seen or seen[-1]["type"] != "reply":
                seen.append(await asyncio.wait_for(live.get(), 5))
            app.state.stream.unwatch(live)
            return [f"{e['data']['from']} to {e['data']['to']}" if e["type"] == "turn.engine_switch" else e["type"] for e in seen]

        first = await ask(text)
        assert first.index("turn.tool_use") < first.index("claude to codex") < first.index("turn.text")
        assert (await http.get("/health")).json()["claude_blocked"] == why
        assert "claude to codex" in await ask("Bring Claude back")
        assert (await http.get("/health")).json()["claude_blocked"] is None
        after = await ask("what do my notes say")
        assert "claude to codex" not in after and "turn.doing" in after


async def test_a_message_about_a_choir_is_offered_a_space(demo):
    app = demo.build_demo("empty", speed=500, now=NOW)
    async with app.router.lifespan_context(app):
        live = app.state.stream.watch()
        await app.state.stream.submit("I joined the harbour choir and rehearsals start on Monday evening")
        while (event := await asyncio.wait_for(live.get(), 5))["type"] != "suggest_space":
            pass
        assert event["data"]["name"] == "Harbour Choir"


async def test_busy_has_running_and_queued_turns_and_stop_ends_one(demo):
    app = demo.build_demo("busy", speed=200, now=NOW)
    async with app.router.lifespan_context(app):
        await demo.open_scene(app, "busy")
        await until(lambda: len(app.state.turns.active()) == 3)
        assert len([m for m, _ in _stream(app) if m.state == "queued"]) == 2
        session = app.state.threads.session_for("Night Radio").id
        await app.state.turns.stop(session)
        await until(lambda: session not in app.state.turns.active())
        assert "stopped" in [m.state for m, space in _stream(app) if space == "Night Radio"]


async def test_approvals_wait_and_an_answer_finishes_the_turn(demo):
    app = demo.build_demo("approval", speed=200, now=NOW)
    async with app.router.lifespan_context(app), client(app) as http:
        await demo.open_scene(app, "approval")
        broker = app.state.approvals
        await until(lambda: len(broker.pending()) == 3)
        waiting = (await http.get("/approvals")).json()
        waiting = waiting if isinstance(waiting, list) else waiting["approvals"]
        send = next(a for a in waiting if a["tool"].endswith("send_imessage"))
        broker.resolve(send["id"], True)
        await until(lambda: any(m.content == demo.APPROVAL.reply for m, _ in _stream(app)))


@pytest.mark.parametrize(("text", "says"), [("write the code for it", "```python"), ("what do my notes say", "Depth Controller")])
async def test_what_you_type_picks_the_turn(demo, text, says):
    app = demo.build_demo("empty", speed=500, now=NOW)
    async with app.router.lifespan_context(app):
        await app.state.stream.submit(text)
        await until(lambda: any(says in m.content for m, _ in _stream(app) if m.role == "assistant"))


async def test_a_reply_arrives_word_by_word_and_only_the_whole_text_is_kept(demo):
    app = demo.build_demo("empty", speed=500, now=NOW)
    async with app.router.lifespan_context(app):
        live = app.state.stream.watch()
        await app.state.stream.submit("what do my notes say")
        events = []
        while not events or events[-1]["type"] != "reply":
            events.append(await asyncio.wait_for(live.get(), 5))
    deltas = [e for e in events if e["type"] == "turn.delta"]
    whole = next(e for e in events if e["type"] == "turn.text")
    assert len(deltas) > 5 and "".join(e["data"]["text"] for e in deltas) == whole["data"]["text"]
    assert deltas[0]["message_id"] == whole["message_id"] and deltas[0]["space"] == whole["space"]
    kinds = {r["type"] for r in app.state.turns.trace._db.execute("SELECT type FROM trace_events").fetchall()}
    assert "text" in kinds and "text_delta" not in kinds


def test_a_big_vault_has_the_size_asked_for(demo):
    demo.build_demo("normal", now=NOW, notes=600)
    vault = Path(os.environ["ONI_VAULT_DIR"])
    notes = list(vault.rglob("*.md"))
    assert len(notes) == 600 and 35 <= len({p.parent for p in notes}) <= 45


async def test_offline_serves_the_page_and_nothing_else(demo, tmp_path):
    (tmp_path / "index.html").write_text("page")

    async def app(scope, receive, send):
        await httpx_ok(send)

    async def httpx_ok(send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"page"})

    async with client(demo.Offline(app, tmp_path)) as http:
        assert (await http.get("/")).text == "page"
        assert (await http.get("/health")).status_code == 503


def test_sealed_process_cannot_reach_the_real_world(tmp_path):
    """In a process of its own: an audit hook cannot be removed again."""
    code = f"""
import importlib.util, os, pwd, socket, sqlite3, subprocess, sys
spec = importlib.util.spec_from_file_location("demo_stack", {str(SCRIPT)!r})
demo = sys.modules["demo_stack"] = importlib.util.module_from_spec(spec); spec.loader.exec_module(demo)
demo.seal_process()
home = pwd.getpwuid(os.getuid()).pw_dir
for name, act in {{
    "program": lambda: subprocess.run(["true"]), "shell": lambda: os.system("true"),
    "network": lambda: socket.create_connection(("192.0.2.1", 80), timeout=1),
    "database": lambda: sqlite3.connect(f"file:{{home}}/.oni/threads.sqlite?mode=ro", uri=True),
    "uri": lambda: sqlite3.connect(f"FILE://{{home}}/.ONI/x%2Esqlite".replace("FILE", "file"), uri=True),
    "file": lambda: open(home + "/.oni/none"), "folder": lambda: os.listdir(home + "/Documents/OniVault"),
}}.items():
    try: act()
    except PermissionError as e: assert "demo stack" in str(e), e
    else: raise SystemExit(name + " was allowed")
open({str(tmp_path / 'fine')!r}, "w").close()
"""
    done = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("port", ["8765", "8770", "8764", "8769"])
def test_refuses_the_real_ports(port):
    done = subprocess.run([sys.executable, str(SCRIPT), "--port", port], check=False, capture_output=True, text=True)
    assert done.returncode != 0 and "belong to the real Oni" in done.stderr

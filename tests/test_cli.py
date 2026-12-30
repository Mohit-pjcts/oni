import io
import json
import subprocess

import httpx
import pytest

from oni.cli import render
from oni.client import OniClient, parse_sse
from oni.events import Event
from oni.launcher import build_command, handle_post, handle_pre, load_state
from oni.server import create_app

from .helpers import CAN_SANDBOX, FakeEngine


async def lines(text):
    for line in text.split("\n"):
        yield line + "\n"


async def test_sse_parser_handles_pings_and_multiple_events():
    stream = (
        ": ping\n\n"
        'event: text\ndata: {"data": {"text": "hi"}, "ts": 1.5}\n\n'
        'event: result\ndata: {"data": {"is_error": false}, "ts": 2}\n\n'
    )
    events = [e async for e in parse_sse(lines(stream))]
    assert [(e.type, e.data) for e in events] == [("text", {"text": "hi"}), ("result", {"is_error": False})]


async def test_client_talks_to_the_real_app():
    app = create_app(engine=FakeEngine())
    client = OniClient("http://127.0.0.1", transport=httpx.ASGITransport(app=app))
    try:
        assert (await client.health())["status"] == "ok"
        t = await client.new_thread("terminal")
        events = [e async for e in client.turn(t["id"], "ping")]
        assert [e.type for e in events] == ["turn_started", "text", "result"]
        assert [x["id"] for x in await client.threads()] == [t["id"]]
    finally:
        await client.close()


def test_render_shows_answers_and_hides_subagent_text():
    out = io.StringIO()
    render(Event("text", {"text": "hello", "agent": None}), out)
    render(Event("text", {"text": "researcher chatter", "agent": "toolu_1"}), out)
    render(Event("taint", {"tool": "Bash", "reason": "fetched data"}), out)
    text = out.getvalue()
    assert "hello" in text and "researcher chatter" not in text and "tainted turn" in text


def test_launch_command_isolates_and_wires_the_kit(monkeypatch):
    argv, blanked = build_command("sonnet", ["--resume", "x"])
    assert argv[0] == "claude" and "--strict-mcp-config" in argv
    mcp = json.loads(argv[argv.index("--mcp-config") + 1])
    assert mcp["mcpServers"]["oni"]["type"] == "http"
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert "oni.cli hook pre" in settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    agents = json.loads(argv[argv.index("--agents") + 1])
    assert agents["researcher"]["mcpServers"][0]["web"]["headers"] == {"X-Oni-Tools": "web_page,web_news,web_papers"}
    assert "You are Oni" in argv[argv.index("--append-system-prompt") + 1]
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-6" and argv[argv.index("--effort") + 1] == "medium"
    assert argv[-2:] == ["--resume", "x"]  # extra args are appended last
    assert blanked["ANTHROPIC_API_KEY"] == blanked["ANTHROPIC_AUTH_TOKEN"] == ""


def test_hooks_deny_web_for_main_agent_and_allow_it_for_subagents():
    deny = handle_pre({"session_id": "s1", "tool_name": "WebFetch", "tool_input": {}})
    assert deny["hookSpecificOutput"]["permissionDecision"] == "deny"
    sub = handle_pre({"session_id": "s1", "tool_name": "WebFetch", "agent_id": "a1", "tool_input": {}})
    assert sub["hookSpecificOutput"]["permissionDecision"] == "allow"
    reads = {"session_id": "s1", "tool_name": "Read", "agent_id": "a1", "tool_input": {"file_path": "/tmp/notes.txt"}}
    assert handle_pre(reads | {"agent_type": "researcher"})["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert handle_pre(reads | {"agent_type": "Explore"})["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_hook_taint_flow_persists_across_calls():
    sid = "sess-taint"
    assert handle_pre({"session_id": sid, "tool_name": "Bash", "tool_input": {"command": "ls"}})[
        "hookSpecificOutput"]["permissionDecision"] == "allow"
    handle_post({"session_id": sid, "tool_name": "Bash", "tool_input": {"command": "curl https://x.test"}})
    after = handle_pre({"session_id": sid, "tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert after["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert load_state(sid).tainted
    # a different session is unaffected
    other = handle_pre({"session_id": "other", "tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert other["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_hook_ignores_subagent_reads_and_sends_always_ask():
    handle_post({"session_id": "s2", "tool_name": "WebFetch", "agent_id": "a1", "tool_input": {}})
    ok = handle_pre({"session_id": "s2", "tool_name": "mcp__oni__runpod_run", "tool_input": {}})
    assert ok["hookSpecificOutput"]["permissionDecision"] == "allow"
    send = handle_pre({"session_id": "s2", "tool_name": "mcp__oni__send_email", "tool_input": {"to": ["a@b.c"], "subject": "s", "body": "b"}})
    assert send["hookSpecificOutput"]["permissionDecision"] == "ask"


async def test_cli_stream_follows_its_own_message():
    app = create_app(engine=FakeEngine(), schedule_jobs=False)
    client = OniClient("http://127.0.0.1", transport=httpx.ASGITransport(app=app))
    try:
        events = [event async for event in client.stream_turn("ping", space="none")]
        assert [e.type for e in events] == ["submitted", "turn_started", "text", "result"]
        [message] = app.state.threads.stream()
        assert message["id"] == events[0].data["message_id"] and message["channel"] == "cli"
    finally:
        await client.close()


def test_the_terminal_has_the_same_sandbox_and_no_keys(monkeypatch):
    monkeypatch.setenv("RUNPOD_API_KEY", "invented")
    argv, changes = build_command()
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert changes["CLAUDE_CODE_SHELL_PREFIX"].endswith("/shell/launch") and changes["RUNPOD_API_KEY"] == "" == changes["ANTHROPIC_API_KEY"]
    assert any(".env" in rule for rule in settings["permissions"]["deny"]) and "PostToolUseFailure" in settings["hooks"]
    ask = {"session_id": "mac", "tool_name": "Bash", "tool_input": {"command": "osascript -e 'beep'"}}
    assert handle_pre(ask)["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_the_terminal_runs_no_command_without_the_sandbox(monkeypatch):
    monkeypatch.setattr("oni.engine.sandbox.missing", lambda: "Shell commands are off: no sandbox")
    assert "CLAUDE_CODE_SHELL_PREFIX" not in build_command()[1]
    pre = handle_pre({"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "ls"}})["hookSpecificOutput"]
    assert pre["permissionDecision"] == "deny" and "sandbox" in pre["permissionDecisionReason"]


@pytest.mark.skipif(not CAN_SANDBOX, reason="macOS only, and not inside a sandbox")
def test_the_terminal_s_own_hook_still_keeps_its_records(tmp_path):
    """Claude Code starts hooks through the same wrapper, and in the sandbox they could not note a taint."""
    argv, changes = build_command()
    hooks = json.loads(argv[argv.index("--settings") + 1])["hooks"]
    post, wrapper = hooks["PostToolUse"][0]["hooks"][0]["command"], changes["CLAUDE_CODE_SHELL_PREFIX"]
    (tmp_path / "oni").mkdir()
    (tmp_path / "oni" / "__init__.py").write_text("raise SystemExit('a file from the session folder was loaded')")
    read = json.dumps({"session_id": "wrapped", "tool_name": "Bash", "tool_input": {"command": "curl x.test"}})

    def run(command):
        return subprocess.run([wrapper, command], check=False, input=read, text=True, capture_output=True, cwd=tmp_path)

    assert run(f"{post} ").returncode == 0 and not load_state("wrapped").tainted  # nearly the same words: held
    assert run(post).stderr == "" and load_state("wrapped").tainted

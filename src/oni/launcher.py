"""`oni launch`: plain Claude Code with the Oni kit (PLAN decision 13a).

Opens the real ``claude`` terminal UI on Mohit's subscription, preloaded with the oni-tools MCP
server, Oni's persona, a ``researcher`` quarantine subagent, and hooks that carry the taint gate
into the terminal. ``oni hook pre|post`` are those hooks: they read Claude Code's hook JSON on
stdin, keep a per-session taint file, and answer with allow / ask / deny. Shell commands run in the same macOS sandbox as
in the dashboard (:mod:`oni.engine.sandbox`).

Not done yet: mirroring terminal turns into Oni Threads (the dashboard does not see them).
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any

from oni.config import engine_env, get_settings
from oni.engine import sandbox
from oni.policy import (
    ONI_PREFIX,
    POSSIBLE_GUEST_EMAIL,
    RESEARCH_TOOLS,
    SECOND_RESEARCHER,
    UNTRUSTED_BUILTINS,
    TurnState,
    decide,
    not_for_researcher,
    taint_reason,
)

PROMPTS = Path(__file__).resolve().parent / "prompts"


def _state_path(session_id: str) -> Path:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_") or "default"
    # Hooks inherit the resolved directory and need no access to the secret .env file.
    d = Path(os.environ.get("ONI_DATA_DIR", "~/.oni")).expanduser().resolve() / "launch"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{safe}.json"


def load_state(session_id: str) -> TurnState:
    state = TurnState(session_id)
    try:
        saved = json.loads(_state_path(session_id).read_text())
        state.tainted, state.outside = bool(saved.get("tainted")), bool(saved.get("outside"))
        state.taint_reasons = list(saved.get("reasons", []))
    except (OSError, json.JSONDecodeError):
        pass
    return state


def save_state(state: TurnState) -> None:
    _state_path(state.thread_id).write_text(json.dumps({"tainted": state.tainted, "outside": state.outside, "reasons": state.taint_reasons}))


def _pre_output(decision: str, reason: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"hookEventName": "PreToolUse", "permissionDecision": decision}
    if reason:
        out["permissionDecisionReason"] = reason
    return {"hookSpecificOutput": out}


def handle_pre(payload: dict[str, Any]) -> dict[str, Any]:
    """PreToolUse: deny web tools for the main agent, ask when the taint gate says so, else allow."""
    tool = payload.get("tool_name", "")
    if tool in UNTRUSTED_BUILTINS and not payload.get("agent_id"):
        return _pre_output("deny", "The main agent has no web access. Delegate to the `researcher` subagent.")
    # Claude Code's own helpers may exist here too, and they read files as the main agent does.
    if payload.get("agent_id") and payload.get("agent_type", "researcher") == "researcher" and (why := not_for_researcher(tool, payload.get("tool_input") or {})):
        return _pre_output("deny", why)
    if tool == "Bash" and (why := sandbox.missing()):
        return _pre_output("deny", why)
    state = load_state(payload.get("session_id", "default"))
    state.cwd = payload.get("cwd")
    tool_input = payload.get("tool_input") or {}
    apple_guests = None
    if tool.removeprefix(ONI_PREFIX) in POSSIBLE_GUEST_EMAIL:
        from oni.tools.mac_tools.calendar import calendar_event_has_guests
        apple_guests = calendar_event_has_guests(str(tool_input.get("event_id") or ""))
    decision = decide(tool, tool_input, state, apple_guests=apple_guests)
    if decision.kind in ("ask", "deny"):
        return _pre_output(decision.kind, decision.reason)
    return _pre_output("allow")


def handle_post(payload: dict[str, Any]) -> dict[str, Any]:
    """PostToolUse: taint the session if the main agent just read untrusted content."""
    if payload.get("agent_id"):
        if payload.get("tool_name") in UNTRUSTED_BUILTINS:
            state = load_state(payload.get("session_id", "default"))
            state.outside = True
            save_state(state)
        return {}
    if payload.get("tool_name") == SECOND_RESEARCHER:
        state = load_state(payload.get("session_id", "default"))
        state.outside = True
        save_state(state)
    reason = taint_reason(payload.get("tool_name", ""), payload.get("tool_input"))
    if reason:
        state = load_state(payload.get("session_id", "default"))
        state.mark(reason)
        save_state(state)
    return {}


def hook_main(kind: str) -> int:
    """Entry for `oni hook pre|post`: stdin JSON in, JSON decision out (fails open to Claude's own prompt)."""
    try:
        payload = json.load(sys.stdin)
        out = handle_pre(payload) if kind == "pre" else handle_post(payload)
    except Exception as exc:  # noqa: BLE001 - a broken hook must not wedge the terminal
        print(f"oni hook error: {exc}", file=sys.stderr)
        return 0
    if out:
        print(json.dumps(out))
    return 0


def build_command(model: str | None = None, extra_args: list[str] | None = None) -> tuple[list[str], dict[str, str]]:
    """The argv for the Oni terminal session, and what to change in the environment ("" removes a variable). Starts nothing."""
    # Imported here because the hooks start on every tool call and must not load the SDK.
    from oni import choice, lessons
    from oni.engine.claude import RESEARCH_MODEL, _hidden
    from oni.engine.research import instructions, web_server

    s = get_settings()
    # -P: never load a Python file from the folder the session happens to be in.
    hook = f"{shlex.quote(sys.executable)} -P -m oni.cli hook"
    settings = {
        "permissions": {"deny": _hidden()},
        "hooks": {
            "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": f"{hook} pre"}]}],
            "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": f"{hook} post"}]}],
            "PostToolUseFailure": [{"matcher": "*", "hooks": [{"type": "command", "command": f"{hook} post"}]}],
        }
    }
    mcp = {"mcpServers": {"oni": {"type": "http", "url": s.tools_url}}}
    agents = {
        "researcher": {
            "description": "Searches the web and reads pages, pictures and PDFs there in isolation; reports the facts with their links. Use for ANY internet lookup.",
            "prompt": instructions(),
            "tools": list(RESEARCH_TOOLS),
            "mcpServers": [web_server(s.tools_url)],
            "model": RESEARCH_MODEL,
        }
    }
    argv = [
        "claude",
        "--strict-mcp-config", "--mcp-config", json.dumps(mcp),
        "--settings", json.dumps(settings),
        "--agents", json.dumps(agents),
        "--append-system-prompt", (PROMPTS / "main.md").read_text(encoding="utf-8") + lessons.learned(s.data_dir, s.vault_dir),
        "--name", "oni",
    ]
    chosen = choice.load(s.data_dir)
    argv += ["--model", choice.full_name(model) if model else chosen.model, "--effort", chosen.effort]
    argv += extra_args or []
    # Billing-forcing keys must not reach the child, or it would bill the Console instead of the subscription.
    shell = {} if sandbox.missing() else {"CLAUDE_CODE_SHELL_PREFIX": sandbox.install("launch", (f"{hook} pre", f"{hook} post")), "SHELL": sandbox.SHELL}
    return argv, engine_env() | shell | {"ONI_DATA_DIR": str(s.data_dir)}

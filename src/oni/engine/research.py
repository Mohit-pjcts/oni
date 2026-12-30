"""The researcher when Codex is the engine: a second, throwaway Codex session that can search the web and nothing else.

Quarantine works because the reader of a stranger's page has no hands. So this session must hold no other tool, and Codex
gives its models a shell, a patch tool and more by itself. Switching features off removes only some of them: the rest hang
on the *model's* entry in Codex's catalogue. The session therefore starts with a catalogue of one model whose entry has
them removed. Checked on codex-cli 0.179.0 by recording the request it sends: one tool is left, the web search, which runs
at OpenAI. Should another ever appear, using it ends the session (:meth:`AppServer.turn`), and every request the session
makes of Oni is refused. If the catalogue cannot be made there is no web, and Oni says so.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import tomllib
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from oni.config import BILLING_KEYS
from oni.engine.app_server import CODEX_BILLING_KEYS, REPLY_S, AppServer, CodexError, Launch
from oni.engine.builtins import cut

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "researcher.md"
ONLY_SEARCH: dict[str, Any] = {
    "apply_patch_tool_type": None, "tool_mode": "direct", "multi_agent_version": None, "multi_agent_reasoning_effort": None,
    "experimental_supported_tools": [], "shell_type": "disabled",
}
ARGS = (
    "-c", 'web_search="live"', "-c", "project_doc_max_bytes=0", "-c", "skills.include_instructions=false",
    "-c", "include_permissions_instructions=false", "-c", "include_environment_context=false", "-c", "tools.update_plan.enabled=false",
    "-c", "tools.experimental_request_user_input.enabled=false",
)
TIME_S = 300
MAX_SUMMARY = 12_000


def instructions() -> str:
    """The researcher's instructions, with today's date: without it, last year's page looks current."""
    return PROMPT.read_text(encoding="utf-8").replace("{today}", datetime.now().strftime("%A %-d %B %Y"))


Seen = Callable[[dict[str, Any]], Awaitable[None]]  # gets each finished webSearch item


async def bundled_models() -> list[dict[str, Any]]:
    """The model catalogue of the installed Codex."""
    exe = shutil.which("codex")
    if exe is None:
        return []
    env = {k: v for k, v in os.environ.items() if k not in (*CODEX_BILLING_KEYS, *BILLING_KEYS)}
    proc = await asyncio.create_subprocess_exec(exe, "debug", "models", "--bundled", env=env, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), REPLY_S)
        models = json.loads(out)["models"]
    except (TimeoutError, ValueError, KeyError, TypeError):
        return []
    finally:
        if proc.returncode is None:
            proc.kill()
    return [m for m in models if isinstance(m, dict) and m.get("slug")]


def configured_model() -> str | None:
    """The model Mohit chose for Codex. Their config file is only ever read."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        model = tomllib.loads((home / "config.toml").read_text(encoding="utf-8")).get("model")
    except (OSError, ValueError):
        return None
    return model if isinstance(model, str) else None


def only_search(models: list[dict[str, Any]], wanted: str | None) -> dict[str, Any]:
    """One model's entry with every tool but the web search removed."""
    entry = next((m for m in models if m["slug"] == wanted), None) or next((m for m in models if m.get("visibility") == "list"), None)
    if entry is None:
        raise CodexError("the web lookup is not available: Codex's model catalogue could not be read, and without it the "
                         "researcher cannot be limited to searching")
    return entry | ONLY_SEARCH


async def research(question: str, *, launch: Launch | None = None, models: Callable[[], Awaitable[list[dict[str, Any]]]] = bundled_models,
                   seen: Seen | None = None, on_limits: Callable[[dict[str, Any]], None] | None = None,
                   used: list[tuple[str, dict[str, Any]]] | None = None) -> str:
    """Ask the researcher and return its summary. Raises CodexError if it cannot be done safely or did not finish."""
    entry = only_search(await models(), os.environ.get("ONI_CODEX_RESEARCH_MODEL") or configured_model())
    with tempfile.TemporaryDirectory(prefix="oni-research-") as box:
        catalogue = Path(box) / "models.json"
        catalogue.write_text(json.dumps({"models": [entry]}), encoding="utf-8")
        args = (*ARGS, "-c", f"model_catalog_json={json.dumps(str(catalogue))}", "-c", f"model={json.dumps(entry['slug'])}")
        try:
            async with asyncio.timeout(TIME_S), await AppServer.start(args, Path(box), launch) as app:
                if on_limits:
                    app.on_limits = on_limits
                try:
                    return await _ask(app, question, seen)
                finally:
                    if used is not None:
                        used.append((app.model, app.tokens))
        except TimeoutError:
            raise CodexError(f"the web lookup took longer than {TIME_S // 60} minutes") from None


async def _ask(app: AppServer, question: str, seen: Seen | None) -> str:
    _, config = await asyncio.gather(app.check_plan(), app.request("config/read", {"includeLayers": False}))
    servers = (config.get("config") or {}).get("mcp_servers") or {}
    thread = await app.thread({
        "baseInstructions": instructions(),
        "developerInstructions": ("Your only tool is the web search, which opens pages too. There is no `Read`: a picture or PDF it cannot "
                                  "open goes under \"Needs a browser\". Answer with the report only."),
        "sandbox": "read-only", "approvalPolicy": "never",
        # Mohit's own MCP servers would start with a normal thread; this kind needs each one named.
        "config": {"mcp_servers": {name: {"enabled": False} for name in servers}},
    })
    answer = ""
    async for method, body in app.turn(thread, question, {"userMessage", "agentMessage", "reasoning", "webSearch"}, effort="medium"):
        item = body.get("item") or {}
        if method != "item/completed":
            continue
        if item.get("type") == "webSearch" and seen:
            await seen(item)
        elif item.get("type") == "agentMessage":
            answer = str(item.get("text") or "")
    if not answer.strip():
        raise CodexError("the researcher came back without an answer")
    return cut(answer, MAX_SUMMARY)

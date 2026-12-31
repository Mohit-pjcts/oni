"""The researcher when Codex is the engine: a second, throwaway Codex session that can search the web and nothing else.

Quarantine works because the reader of a stranger's page has no hands. So this session must hold nothing that acts, and Codex
gives its models a shell, a patch tool and more by itself. Switching features off removes only some of them: the rest hang
on the *model's* entry in Codex's catalogue. The session therefore starts with a catalogue of one model whose entry has
them removed. Checked on codex-cli 0.179.0 by recording the request it sends: one tool is left, the web search, which runs
at OpenAI. Oni adds its three readers of the public web (:mod:`oni.webread`). Should another tool ever appear, using it ends the
session (:meth:`AppServer.turn`), and every other request the session makes of Oni is refused. If the catalogue cannot be made there is no web, and Oni says so.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
import tomllib
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from oni import webread
from oni.config import BILLING_KEYS
from oni.engine.app_server import CODEX_BILLING_KEYS, REPLY_S, AppServer, CodexError, Launch
from oni.engine.builtins import cut
from oni.policy import WEB_ONI_TOOLS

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


def web_server(tools_url: str) -> dict[str, Any]:
    """The Claude researcher's own connection to oni-tools: it shows the web tools, which nobody else is shown."""
    return {"web": {"type": "http", "url": tools_url, "headers": {"X-Oni-Tools": ",".join(WEB_ONI_TOOLS)}}}


# The word the instructions ask for, or the CLI's own when the service itself stopped the answer.
_DECLINED = re.compile(r"\bDECLINED:|unable to respond to this request|violates? our usage policy", re.IGNORECASE)


def declined(report: str) -> bool:
    return bool(_DECLINED.search(report))


class Pace:
    """Keeps a lookup from going on for minutes: reminders to report, and an end. Mohit is waiting, and a model that can always open one more
    page does: it had a fee after 19 seconds and went on for 60."""

    # When to remind (and again after as much), and when to end: seconds and lookups.
    QUICK, ORDINARY, THOROUGH = ((12.0, 3), (80.0, 26)), ((40.0, 12), (80.0, 26)), ((90.0, 25), (240.0, 60))

    def __init__(self) -> None:
        self._began: dict[str, float] = {}
        self._calls: dict[str, int] = {}
        self._told: dict[str, int] = {}
        self._briefs = [self.QUICK]

    def brief(self, question: str) -> None:
        """How deep to go stands in the question. Of several in one turn, the one that needs most time counts."""
        thorough, quick = (re.search(p, question, re.IGNORECASE) for p in (r"\bthorough|\bin[ -]depth\b", r"\bquick facts?\b"))
        self._briefs.append(self.THOROUGH if thorough else self.QUICK if quick else self.ORDINARY)

    def _limits(self) -> tuple[tuple[float, int], tuple[float, int]]:
        return max(self._briefs) if len(self._briefs) > 1 else self.ORDINARY

    def over(self, agent: str) -> str | None:
        """Count one lookup. Why it may not run any more, or None."""
        now, last = time.monotonic(), self._limits()[1]
        spent, self._calls[agent] = now - self._began.setdefault(agent, now), self._calls.get(agent, 0) + 1
        if spent > last[0] or self._calls[agent] > last[1]:
            return "No more lookups: the time for this question is up. Write your report now with what you have, and name what is open."
        return None

    def remind(self, agent: str) -> str | None:
        spent, calls = time.monotonic() - self._began.get(agent, time.monotonic()), self._calls.get(agent, 0)
        soon = self._limits()[0]
        due = int(max(spent / soon[0], calls / soon[1]))
        if due <= self._told.get(agent, 0):
            return None
        self._told[agent] = due
        return (f"{calls} lookups in {spent:.0f} seconds so far, and Mohit is waiting. Is the question itself answered from a page you trust? Then write the report "
                "now: no second proof of a plain fact, no extras, and what is open goes under \"Not settled\". Go on only for a part that has no answer yet.")


ASK_ANOTHER = ("The researcher declined at least part of this. If Mohit's question is still open, ask `second_researcher` (a tool of yours; load it "
               "if needed) that part once, in plain words. If it declines as well, tell him plainly what neither would answer.")

Seen = Callable[[dict[str, Any]], Awaitable[None]]  # gets each lookup: a finished webSearch item, or a call of one of the readers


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


def _tool(name: str, description: str, required: str, **others: dict[str, Any]) -> dict[str, Any]:
    return {"type": "function", "name": name, "description": description, "inputSchema": {
        "type": "object", "properties": {required: {"type": "string"}, **others}, "required": [required], "additionalProperties": False}}


READERS = [
    _tool("web_page", "Read a web page, PDF, picture or data address (JSON, RSS) whole, with its dates. `find`: only the places with these words, searched in all of it. "
          "`part`: the next 20,000 characters. `links`: its links and pictures. `script`: open it in a browser first, for a page that is empty or shows placeholders.", "url",
          find={"type": "array", "items": {"type": "string"}}, part={"type": "integer"}, links={"type": "boolean"}, script={"type": "boolean"}),
    _tool("web_news", "The newest news reports on something, newest first, each with its date.", "query", days={"type": "integer"}),
    _tool("web_papers", "Studies and reviews with abstract, kind, date and citations. A few plain English words. `since`: a year.", "query", since={"type": "integer"}),
]


async def use_reader(name: Any, args: Any) -> dict[str, Any]:
    """One call of Codex's researcher. There are three tools it may ask Oni for; anything else gets a no."""
    args = args if isinstance(args, dict) else {}
    try:
        if name == "web_page":
            got = await webread.read(str(args.get("url") or ""), [str(w) for w in args.get("find") or []], int(args.get("part") or 1),
                                     bool(args.get("links")), bool(args.get("script")))
            if not isinstance(got, str):
                return {"success": True, "contentItems": [{"type": "inputImage", "imageUrl": webread.data_url(got)}]}
        elif name == "web_news":
            got = await webread.news(str(args.get("query") or ""), int(args.get("days") or 7))
        elif name == "web_papers":
            got = await webread.papers(str(args.get("query") or ""), int(args.get("since") or 0))
        else:
            return {"success": False, "contentItems": [{"type": "inputText", "text": "The researcher does not have that tool."}]}
    except (webread.WebError, TypeError, ValueError) as exc:
        return {"success": False, "contentItems": [{"type": "inputText", "text": f"Error: {exc}"}]}
    return {"success": True, "contentItems": [{"type": "inputText", "text": got}]}


async def _ask(app: AppServer, question: str, seen: Seen | None) -> str:
    _, config = await asyncio.gather(app.check_plan(), app.request("config/read", {"includeLayers": False}))
    servers = (config.get("config") or {}).get("mcp_servers") or {}
    thread = await app.thread({
        "baseInstructions": instructions(),
        "isolatedDynamicTools": True, "dynamicTools": READERS,
        "developerInstructions": ("Your tools are the web search and `web_page`, `web_news` and `web_papers`. There is no `WebFetch` and no `Read`: "
                                  "`web_page` shows you pictures and reads PDFs. Answer with the report only."),
        "sandbox": "read-only", "approvalPolicy": "never",
        # Mohit's own MCP servers would start with a normal thread; this kind needs each one named.
        "config": {"mcp_servers": {name: {"enabled": False} for name in servers}},
    })
    answer, pace = "", Pace()
    pace.brief(question)

    async def on_tool(params: dict[str, Any]) -> dict[str, Any]:
        name, args = params.get("tool"), params.get("arguments")
        if isinstance(args, str):
            args = json.loads(args)
        if seen and name in WEB_ONI_TOOLS:
            await seen({"id": params.get("callId"), "tool": name, "input": args})
        if why := pace.over("codex"):
            return {"success": False, "contentItems": [{"type": "inputText", "text": why}]}
        reply = await use_reader(name, args)
        if hint := pace.remind("codex"):
            reply["contentItems"].append({"type": "inputText", "text": hint})
        return reply

    app.on_tool = on_tool
    async for method, body in app.turn(thread, question, {"userMessage", "agentMessage", "reasoning", "webSearch", "dynamicToolCall"}, effort="medium"):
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

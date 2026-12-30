"""The tools a Codex turn gets, and the translation from what Codex calls them to what they really are.

oni-tools is reached over MCP by Oni itself, not by Codex: a call Codex made straight to that server would pass no gate.
Codex sees plain names (it reserves ``mcp__``), and with a hundred tools only the everyday ones carry their full description
from the start. The others are found with ``find_tools`` and run with ``call_tool``.

:meth:`Toolbox.resolve` is the only way from a name Codex used to something that can run. It undoes ``call_tool``, so the
gate, the events and the transcript always see the real tool with its real arguments, and it checks those against the
tool's schema first: Mohit is never asked to approve a call that could not have worked.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Protocol, Self

import httpx2
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from oni.engine import builtins
from oni.engine.builtins import Output, cut
from oni.policy import ONI_PREFIX, SECOND_RESEARCHER

log = logging.getLogger(__name__)

MAX_ONI_CHARS = 100_000  # of one oni-tools result, about what Claude Code lets through
CALL_S = 60 * 60  # generation and Mac control can take many minutes; Stop ends a call sooner
CONNECT_S = 20
FIND, CALL, RESEARCH = "find_tools", "call_tool", "Agent"
FOUND = 6
# Described from the start: what most turns use. Everything else is one find_tools away.
EVERYDAY = ("search_vault", "read_vault_note", "vault_writeback", "search_conversations", "contacts_search", "send_imessage",
            "schedule_add", "schedule_task", "list_board_tasks", "add_board_task", "move_board_task", "google_calendar_events",
            "google_calendar_create_event", "reminders_create", "search_emails", "read_email", "notify_me")

RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {"description": {"type": "string", "description": "The question in a few words."},
                   "prompt": {"type": "string", "description": "The full question with all the context it needs: the researcher sees nothing else."},
                   "subagent_type": {"type": "string", "enum": ["researcher"]}},
    "required": ["prompt"], "additionalProperties": False,
}


@dataclass(frozen=True)
class OniTool:
    name: str  # without the mcp__oni__ prefix
    description: str
    schema: dict[str, Any]


class ToolServer(Protocol):
    """oni-tools as a turn sees it. Tests put a fake here."""

    tools: list[OniTool]

    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, *exc: object) -> None: ...
    async def call(self, name: str, args: dict[str, Any]) -> Output: ...


class OniTools:
    """One MCP session with oni-tools, kept for a turn. ``space`` tells the server whose media folder to use."""

    def __init__(self, url: str, space: str | None = None) -> None:
        self.url, self.space = url, space
        self.tools: list[OniTool] = []
        self._session: ClientSession | None = None
        self._done = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        # The MCP client must be opened and closed by one task, and a turn's calls come from several.
        self._task = asyncio.create_task(self._serve(ready))
        try:
            await asyncio.wait_for(asyncio.shield(ready), CONNECT_S)
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def _serve(self, ready: asyncio.Future[None]) -> None:
        headers = {"X-Oni-Space": self.space} if self.space else None
        try:
            async with (create_mcp_http_client(headers, httpx2.Timeout(30, read=CALL_S)) as http,
                        # A screenshot is one event and larger than the default limit.
                        streamable_http_client(self.url, http_client=http, max_sse_event_size=64 * 1024 * 1024) as (read, write),
                        ClientSession(read, write) as session):
                await session.initialize()
                listed = await session.list_tools()
                self.tools = [OniTool(t.name, t.description or "", t.input_schema) for t in listed.tools]
                self._session = session
                ready.set_result(None)
                await self._done.wait()
        except Exception as exc:  # noqa: BLE001 - a tool server that is down must not end the turn
            if ready.done():
                log.info("the connection to oni-tools ended: %s", type(exc).__name__)
            else:
                ready.set_exception(ConnectionError("oni-tools is not reachable"))
        finally:
            self._session = None

    async def __aexit__(self, *exc: object) -> None:
        self._done.set()
        if self._task is not None:
            _, late = await asyncio.wait({self._task}, timeout=5)
            for task in late:
                task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def call(self, name: str, args: dict[str, Any]) -> Output:
        if self._session is None:
            return Output("Error: oni-tools is not reachable, so this did not run", ok=False)
        result = await self._session.call_tool(name, args, read_timeout_seconds=CALL_S)
        texts, images = [], []
        for block in getattr(result, "content", []):
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "image":
                images.append(f"data:{block.mime_type};base64,{block.data}")
        return Output(cut("\n".join(texts), MAX_ONI_CHARS), ok=not getattr(result, "is_error", False), images=images)


@dataclass(frozen=True)
class Call:
    """A call that can run: the tool's real name, as the gate and the events know it, and arguments that fit it."""

    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Mistake:
    """A call that cannot run, with what to tell the model. ``name`` is the real tool, if there is one."""

    message: str
    name: str | None = None
    args: Any = None


def _usage(schema: dict[str, Any]) -> str:
    required = schema.get("required") or []
    names = [f"{name} ({spec.get('type', 'any') if isinstance(spec, dict) else 'any'}{', required' if name in required else ''})"
             for name, spec in (schema.get("properties") or {}).items()]
    return ", ".join(names) or "no arguments"


def _problem(name: str, args: Any, schema: dict[str, Any]) -> str | None:
    """Why these arguments do not fit, naming the ones that would. An argument the tool does not have is refused, not
    dropped: a rule might have looked at it, or the model believes it did something."""
    if not isinstance(args, dict):
        return f"The arguments of {name} must be an object with: {_usage(schema)}"
    strict = schema if "additionalProperties" in schema else schema | {"additionalProperties": False}
    try:
        errors = sorted(Draft202012Validator(strict).iter_errors(args), key=lambda e: list(map(str, e.path)))
    except SchemaError:
        errors = []
    if not errors:
        return None
    what = "; ".join(f"{'.'.join(map(str, e.path))}: {e.message}" if e.path else e.message for e in errors[:3])
    return f"{name} was not run: {what[:600]}. It takes: {_usage(schema)}. Call it again with these names."


def _parsed(args: Any) -> Any:
    """Models sometimes write the arguments object as a string of JSON."""
    if isinstance(args, str):
        try:
            return json.loads(args)
        except ValueError:
            return args
    return {} if args is None else args


class Toolbox:
    """What one turn may call. An allowlisted job gets exactly its oni-tools: no built-in, no researcher, no finder."""

    def __init__(self, oni: list[OniTool], allowlist: tuple[str, ...] | None = None, research: bool = True) -> None:
        self.allowlist = allowlist
        # The second researcher is Codex's: here that is the first one already.
        self.oni = {t.name: t for t in oni if (t.name != SECOND_RESEARCHER.removeprefix(ONI_PREFIX) if allowlist is None else t.name in allowlist)}
        self.research = research and allowlist is None
        self.direct = list(self.oni) if allowlist is not None else [n for n in EVERYDAY if n in self.oni]

    @property
    def others(self) -> list[str]:
        return sorted(set(self.oni) - set(self.direct))

    def specs(self) -> list[dict[str, Any]]:
        """The tools as Codex is told about them."""
        out = [(n, self.oni[n].description, self.oni[n].schema) for n in self.direct]
        if self.allowlist is None:
            out += [(n, builtins.SCHEMAS[n][0], builtins.schema(n)) for n in builtins.SCHEMAS]
        if self.research:
            out.append((RESEARCH, ("Ask the `researcher`: it searches the web in isolation and reports the facts with their links. "
                        "Use it for ANY internet lookup; you have no web access yourself."), RESEARCH_SCHEMA))
        if self.others:
            out += [
                (FIND, ("Look up more of Oni's tools by name or by what they do. Returns their descriptions and arguments; run them with "
                       f"{CALL}. They are: {', '.join(self.others)}."),
                 {"type": "object", "properties": {"query": {"type": "string", "description": "Tool names, or words for what you want to do."}},
                  "required": ["query"], "additionalProperties": False}),
                (CALL, f"Run one of the tools {FIND} describes. Look a tool up before its first use.",
                 {"type": "object", "properties": {"name": {"type": "string"}, "arguments": {"type": "object", "description": "The tool's own arguments."}},
                  "required": ["name", "arguments"], "additionalProperties": False}),
            ]
        return [{"type": "function", "name": n, "description": d, "inputSchema": s} for n, d, s in out]

    def resolve(self, name: Any, args: Any) -> Call | Mistake:
        """What a call really is. Never raises: whatever Codex sends, the answer is a checked call or a mistake."""
        args = _parsed(args)
        if name == CALL and self.others:
            if not isinstance(args, dict) or set(args) - {"name", "arguments"} or not isinstance(args.get("name"), str):
                return Mistake(f'{CALL} takes "name" (the tool) and "arguments" (its own arguments), nothing else.')
            name, args = args["name"].strip().removeprefix(ONI_PREFIX), _parsed(args.get("arguments"))
            if name not in self.oni:  # also what refuses a wrapper inside a wrapper, or a built-in through it
                return Mistake(f"There is no tool called {name[:80]!r} to run with {CALL}. Use {FIND}, or call the tool directly.")
        if not isinstance(name, str):
            return Mistake("That is not a tool.")
        bare = name.removeprefix(ONI_PREFIX)
        if bare in self.oni:
            real, schema = ONI_PREFIX + bare, self.oni[bare].schema
        elif self.allowlist is None and name in builtins.SCHEMAS:
            real, schema = name, builtins.schema(name)
        elif name == RESEARCH and self.research:
            real, schema = name, RESEARCH_SCHEMA
        elif name == FIND and self.others:
            real, schema = name, {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
        elif self.allowlist is not None:
            return Mistake(f"{bare[:80]} is not available to this background job. It has: {', '.join(self.oni) or 'no tools'}.")
        else:
            return Mistake(f"There is no tool called {bare[:80]!r}. Use {FIND} to look for one.")
        if why := _problem(bare, args, schema):
            return Mistake(why, real, args)
        return Call(real, args)

    def find(self, query: str) -> str:
        """The tools that fit best, with everything needed to call them."""
        words = set(re.findall(r"[a-z0-9]+", query.lower())) - {"the", "a", "to", "of", "and", "or", "tool", "tools", "select"}

        def score(tool: OniTool) -> float:
            name = set(tool.name.split("_"))
            text = set(re.findall(r"[a-z0-9]+", tool.description.lower()))
            return 10 * (tool.name in query) + 3 * len(words & name) + len(words & text)

        best = sorted((t for t in self.oni.values() if score(t) > 0), key=score, reverse=True)[:FOUND]
        if not best:
            return f"Nothing fits {query!r}. Oni's tools are: {', '.join(sorted(self.oni))}"
        return "\n\n".join(f"{t.name}\n{t.description}\nArguments: {json.dumps(t.schema, ensure_ascii=False)}" for t in best)

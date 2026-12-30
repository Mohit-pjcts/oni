"""oni-tools: one standalone MCP server holding all of Oni's tools (PLAN decision 8).

Served over streamable HTTP on 127.0.0.1 so the Claude engine, the `oni` terminal launcher and
(later) a Codex engine all mount the same tools. Loopback only: the tools can act on Mohit's
machine and accounts, so the server never binds a public interface.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import uvicorn
from mcp import MCPError
from mcp.server.mcpserver import MCPServer
from mcp.types import INVALID_PARAMS

from oni.config import LOOPBACK_HOSTS, get_settings
from oni.family import end_with_parent
from oni.media import SPACE_MEDIA
from oni.policy import WEB_ONI_TOOLS
from oni.spaces import SpaceRegistry
from oni.tools import (
    board_tools,
    codex_tools,
    conversation_tools,
    elevenlabs_tools,
    google_tools,
    mac_tools,
    misc_tools,
    own_code_tools,
    phone_tools,
    runpod_tools,
    runpod_volume_tools,
    schedule_tools,
    skill_tools,
    stage_tools,
    task_tools,
    vault_tools,
    web_tools,
)
from oni.tools.context import ToolContext

log = logging.getLogger(__name__)

# Modules whose ``register(server, ctx)`` add tools. Capability modules (Codex, ElevenLabs,
# RunPod) append themselves here as they are built.
MODULES = [vault_tools, conversation_tools, misc_tools, codex_tools, elevenlabs_tools, runpod_tools, mac_tools, google_tools, board_tools, schedule_tools, task_tools, stage_tools, phone_tools, runpod_volume_tools, own_code_tools, skill_tools, web_tools]

# Claude Code normally shows the model tool NAMES only, and the model then guesses the arguments of its first call. These
# are the tools it calls most, so their schemas are always sent. Every one costs (cached) tokens in every session.
ALWAYS_LOADED = frozenset({
    "search_vault", "read_vault_note", "vault_writeback", "search_conversations", "contacts_search", "send_imessage",
    "schedule_add", "schedule_task", "add_board_task", "move_board_task", "google_calendar_create_event",
    "reminders_create", "notify_me", "save_skill", "open_skill", "skill_result",
    # Looked up again and again in real use, at a model call (about 1.5 s) each time, even those that need no arguments.
    "backstage", "backstage_look", "iphone", "open_app", "schedule_list", "list_board_tasks", "list_scheduled_tasks",
    "reminders_list", "calendar_list_events", "google_calendar_events", "google_calendar_now", "list_inbox_threads",
    "search_emails", "read_imessages", "list_chats", "read_chat", "send_message", "compose_whatsapp",
})
TOOLS_HEADER = "x-oni-tools"  # the only tools a restricted caller (a background job) may see, comma-separated


def _header(ctx: Any, name: str) -> str:
    """An HTTP header of the request behind an MCP call, or "" (in-process tests have none)."""
    headers = getattr(getattr(ctx, "request", None), "headers", None)
    return (headers.get(name) or "") if headers is not None else ""


async def only_listed_tools(ctx: Any, call_next: Any) -> Any:
    """Show a background job its own few tools instead of all of them (about 26,000 tokens of schemas), and refuse the rest
    here as well as in the engine's gate. Who names no tools gets all but the researcher's."""
    allowed = {t.strip() for t in _header(ctx, TOOLS_HEADER).split(",") if t.strip()}

    def may(name: Any) -> bool:
        return name in allowed if allowed else name not in WEB_ONI_TOOLS

    if ctx.method == "tools/call" and not may((ctx.params or {}).get("name")):
        raise MCPError(INVALID_PARAMS, "that tool is not available to this background job" if allowed else "only the researcher has this tool")
    result = await call_next(ctx)
    if ctx.method == "tools/list":  # middleware sees the answer as it goes over the wire
        return {**result, "tools": [t for t in result["tools"] if may(t["name"])]}
    return result


class SpaceAwareServer(MCPServer):
    """Reads the calling session's ``X-Oni-Space`` header so media lands in that Space's ``Oni/media/``.

    The header carries only a Space id; the folder comes from this process's own registry of Vault home
    notes, so a caller can never point a write at an arbitrary path.
    """

    def __init__(self, *args, spaces: SpaceRegistry | None = None, **kwargs) -> None:
        super().__init__(*args, middleware=[only_listed_tools], **kwargs)
        self.spaces = spaces

    async def list_tools(self):
        """Every tool, with the most used ones marked so that Claude Code loads their schemas up front."""
        return [t.model_copy(update={"meta": {**(t.meta or {}), "anthropic/alwaysLoad": True}}) if t.name in ALWAYS_LOADED else t
                for t in await super().list_tools()]

    async def call_tool(self, name, arguments, context=None):
        space = None
        try:
            request = context.request_context.request if context is not None else None
            sid = request.headers.get("x-oni-space") if request is not None else None
            if sid and self.spaces and (found := self.spaces.get(sid)):
                space = (found.id, found.media_dir)
        except (AttributeError, LookupError, TypeError):  # no HTTP request (in-process tests) or no context yet
            space = None
        token = SPACE_MEDIA.set(space)
        try:
            return await super().call_tool(name, arguments, context)
        finally:
            SPACE_MEDIA.reset(token)


def build_server(ctx: ToolContext | None = None) -> MCPServer:
    ctx = ctx or ToolContext.build()
    spaces = SpaceRegistry(ctx.settings.vault_dir)
    ctx.media._extra_roots = lambda: [(s.id, s.media_dir) for s in spaces.list()]
    server = SpaceAwareServer("oni-tools", instructions="Oni's tools: Vault memory, media, notifications, paid generation.",
                              spaces=spaces)
    for module in MODULES:
        module.register(server, ctx)
    return server


async def serve(ctx: ToolContext) -> None:
    """Serve oni-tools and run the RunPod watchdog beside it in one event loop."""
    settings = ctx.settings
    server = build_server(ctx)
    http = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), host=settings.tools_host,
                                         port=settings.tools_port, log_level="info"))
    watchdog = asyncio.create_task(ctx.extras["watchdog"].run_forever())
    try:
        await http.serve()
    finally:
        watchdog.cancel()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    if settings.tools_host not in LOOPBACK_HOSTS:
        raise SystemExit("oni-tools must bind a loopback address")
    end_with_parent()
    ctx = ToolContext.build(settings)
    ctx.vault.index.warm_in_background()
    asyncio.run(serve(ctx))


if __name__ == "__main__":
    main()

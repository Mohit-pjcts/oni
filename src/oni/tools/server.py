"""oni-tools: one standalone MCP server holding all of Oni's tools (PLAN decision 8).

Served over streamable HTTP on 127.0.0.1 so the Claude engine, the `oni` terminal launcher and
(later) a Codex engine all mount the same tools. Loopback only: the tools can act on Mohit's
machine and accounts, so the server never binds a public interface.
"""

from __future__ import annotations

import asyncio
import logging

import uvicorn
from mcp.server.mcpserver import MCPServer

from oni.config import LOOPBACK_HOSTS, get_settings
from oni.tools import (
    board_tools,
    codex_tools,
    elevenlabs_tools,
    google_tools,
    mac_tools,
    misc_tools,
    phone_tools,
    runpod_tools,
    runpod_volume_tools,
    schedule_tools,
    stage_tools,
    vault_tools,
)
from oni.tools.context import ToolContext

log = logging.getLogger(__name__)

# Modules whose ``register(server, ctx)`` add tools. Capability modules (Codex, ElevenLabs,
# RunPod) append themselves here as they are built.
MODULES = [vault_tools, misc_tools, codex_tools, elevenlabs_tools, runpod_tools, mac_tools, google_tools, board_tools, schedule_tools, stage_tools, phone_tools, runpod_volume_tools]


def build_server(ctx: ToolContext | None = None) -> MCPServer:
    ctx = ctx or ToolContext.build()
    server = MCPServer("oni-tools", instructions="Oni's tools: Vault memory, media, notifications, paid generation.")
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
    ctx = ToolContext.build(settings)
    ctx.vault.index.warm_in_background()
    asyncio.run(serve(ctx))


if __name__ == "__main__":
    main()

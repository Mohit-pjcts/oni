"""The two tools with which Oni changes its own code (:mod:`oni.own_code`)."""

from __future__ import annotations

import asyncio

from mcp.server.mcpserver import MCPServer

from oni import own_code
from oni.tools.context import ToolContext


def register(server: MCPServer, ctx: ToolContext) -> None:
    @server.tool()
    async def own_code_start(what: str) -> str:
        """Begin a change to Oni's own code (its server, tools, prompts, Stage or the page): a fix or a new ability. `what` says
        in a few words what will change. Returns a fresh copy of the code. Change files there with Edit and Write (a shell can
        read them but not change them), with tests, then call own_code_finish."""
        try:
            change, folder = await asyncio.to_thread(own_code.start, what)
        except own_code.ChangeError as exc:
            return f"Error: {exc}"
        return (f"Change `{change}`: the copy is at {folder}. Read its CLAUDE.md first, keep the change small, and add or adjust a test. "
                f"Then own_code_finish(change=\"{change}\", summary=...).")

    @server.tool()
    async def own_code_finish(change: str, summary: str) -> str:
        """Test a change from own_code_start and put it live. Runs every test, then Oni restarts itself when idle and takes the
        change back if it does not come up. `summary` is the commit message: what changed and why. Takes about two minutes."""
        try:
            return await own_code.finish(change, summary)
        except own_code.ChangeError as exc:
            return f"Error: {exc}"

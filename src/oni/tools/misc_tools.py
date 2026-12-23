"""Small utility tools for oni-tools: notifications and the Media Library listing."""

from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer

from oni.tools.context import ToolContext


def register(server: MCPServer, ctx: ToolContext) -> None:
    @server.tool()
    def notify_me(message: str) -> str:
        """Send Mohit a short iMessage on his own phone. Use when a long job finishes, something
        needs his attention, or he asked to be told. The recipient is fixed to him; you cannot
        message anyone else with this."""
        return ctx.notifier.notify(message)

    @server.tool()
    def list_media(kind: str = "", limit: int = 20) -> str:
        """List recent files in the Media Library (generated images, audio, video, models) with
        their prompts and costs. `kind` is one of image, audio, video, model, text, other."""
        items = ctx.media.list(kind or None, limit=min(max(limit, 1), 100))
        if not items:
            return f"The Media Library has no {kind} files." if kind else "The Media Library is empty."
        rows = [
            {"path": str(i.path), "kind": i.kind, **{k: i.meta[k] for k in ("prompt", "engine", "cost_usd") if k in i.meta}}
            for i in items
        ]
        return json.dumps(rows, indent=2)

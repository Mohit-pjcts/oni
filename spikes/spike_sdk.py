"""A1 spike: verify the installed claude-agent-sdk against the plan's assumptions.

Checks (live, on the subscription, Haiku to keep usage small):
  1. auth: the init SystemMessage reports claude.ai login, not an API key;
  2. an external streamable-HTTP MCP server is mounted and its tool is callable;
  3. can_use_tool fires for MCP tools and built-ins under permission_mode="default";
  4. PostToolUse hooks fire (taint-gate mechanism);
  5. RateLimitEvent / ResultMessage shapes.
What it showed is in STEPS.md, section 2. Run it again before moving to a new major version of the SDK.
Run: .venv/bin/python spikes/spike_sdk.py
"""

from __future__ import annotations

import asyncio
import os
import threading

import uvicorn
from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    PermissionResultAllow,
)
from mcp.server.mcpserver import MCPServer

PORT = 8799
server = MCPServer("spike")


@server.tool()
def echo(text: str) -> str:
    """Echo text back, prefixed."""
    return f"echo:{text}"


def run_server() -> None:
    uvicorn.run(server.streamable_http_app(), host="127.0.0.1", port=PORT, log_level="warning")


calls: list[str] = []
hooks_seen: list[str] = []


async def can_use_tool(name, tool_input, ctx):
    calls.append(name)
    return PermissionResultAllow()


async def post_hook(input_data, tool_use_id, context):
    hooks_seen.append(input_data.get("tool_name", "?"))
    return {}


async def main() -> None:
    threading.Thread(target=run_server, daemon=True).start()
    await asyncio.sleep(1.5)
    env = {k: "" for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    for k in env:
        os.environ.pop(k, None)
    opts = ClaudeAgentOptions(
        model="haiku",
        permission_mode="default",
        can_use_tool=can_use_tool,
        hooks={"PostToolUse": [HookMatcher(hooks=[post_hook])]},
        mcp_servers={"oni": {"type": "http", "url": f"http://127.0.0.1:{PORT}/mcp"}},
        max_turns=6,
        cwd="/tmp",
        setting_sources=None,
    ) if "setting_sources" in ClaudeAgentOptions.__dataclass_fields__ else ClaudeAgentOptions(
        model="haiku",
        permission_mode="default",
        can_use_tool=can_use_tool,
        hooks={"PostToolUse": [HookMatcher(hooks=[post_hook])]},
        mcp_servers={"oni": {"type": "http", "url": f"http://127.0.0.1:{PORT}/mcp"}},
        max_turns=6,
        cwd="/tmp",
    )
    async with ClaudeSDKClient(options=opts) as client:
        await client.query("Call the mcp__oni__echo tool with text 'hi'. Then run the Bash command `echo ok`. Then reply DONE.")
        async for msg in client.receive_response():
            kind = type(msg).__name__
            if kind == "SystemMessage":
                d = msg.data
                print("SYSTEM", msg.subtype, {k: d.get(k) for k in ("apiKeySource", "model", "permissionMode")},
                      "mcp:", d.get("mcp_servers"))
            elif kind == "RateLimitEvent":
                print("RATELIMIT", msg.rate_limit_info)
            elif kind == "ResultMessage":
                print("RESULT", msg.subtype, msg.is_error, msg.result, "session", msg.session_id,
                      "cost", msg.total_cost_usd, "terminal", msg.terminal_reason)
            else:
                print(kind, str(getattr(msg, "content", ""))[:200])
    print("can_use_tool calls:", calls)
    print("PostToolUse hooks:", hooks_seen)


asyncio.run(main())

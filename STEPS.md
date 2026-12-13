# STEPS: build log

Chronological record. Numbered groups, per-entry date, the why alongside the what.

## 1. Scaffold (2026-12-14)

1.1 Planned Oni v2 in a grilling session (see `PLAN.md`): Agent SDK on the Claude
subscription, one agent + subagents, standalone `oni-tools` MCP server, taint gate +
quarantine, Codex/ElevenLabs/RunPod as tools, Vault upgrade only in v2.

1.2 Created `~/Documents/summer26/oni`, Python 3.12 venv via uv. Installed
`claude-agent-sdk` 0.2.193 (bundles Claude Code CLI 2.1.346) and `mcp` 2.3.0.
**Why this matters:** `mcp` 2.x renamed `FastMCP` to `mcp.server.mcpserver.MCPServer`;
the old import raises. Checked installed reality before writing code against it.

1.3 Verified `claude-agent-sdk` surface before building: `ClaudeAgentOptions` has
`can_use_tool`, `hooks` (PreToolUse/PostToolUse/...), `mcp_servers` with
`{"type": "http", "url": ...}`, `resume`/`session_id`, `AgentDefinition` for
subagents, `max_budget_usd`, and the stream carries `RateLimitEvent`
(`status`, `utilization`, `resets_at`, `rate_limit_type`). That event is what the
background-job deferral (decision 16) and Phase B failover key off.

1.4 Repo hygiene: `.gitignore` written before the first commit (secrets, SQLite
stores, vault benchmark, node/tauri artifacts). `.env.example` holds placeholders only.
Authorized by Mohit to commit/push this repo as work proceeds (CLAUDE.md, Git).

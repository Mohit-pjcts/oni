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

## 2. A1 spike: Agent SDK on the subscription (2026-12-14)

2.1 `spikes/spike_sdk.py`, one live Haiku turn: mounts a local streamable-HTTP MCP
server, calls its tool plus Bash, with `can_use_tool` and a PostToolUse hook installed.
Findings (all verified live, nothing assumed):
- **Subscription auth works:** init message `apiKeySource: none`, model `claude-haiku-5-5`.
  Cost reported ~$0.0017 is the SDK's token estimate, not a charge.
- **HTTP MCP works**: server status `connected`, tool result returned.
- **The SDK inherits the user's whole Claude Code setup** (plugins, claude.ai connectors
  like Gmail/Slack, user settings). Oni must not. Fix: `setting_sources=[]` +
  `strict_mcp_config=True` (tested in `tests/test_engine.py`).
- **`can_use_tool` fires for MCP tools but NOT for read-only built-ins** (`echo ok` was
  auto-allowed by the CLI). Fine for the gate: reads don't need one. Destructive Bash,
  Write/Edit and every oni-tools call do reach it.
- **PostToolUse hooks fire for every tool**, including the SDK's own `ToolSearch`, and
  carry `agent_id` for subagent calls, which is how quarantine readers are exempted.
- **Usage data lives in `RateLimitEvent.rate_limit_info.raw["unifiedWindows"]`**
  (`five_hour`/`seven_day` `.utilization`, fraction 0..1). The typed `.utilization` is
  `None`. First reading: 5-hour 18%, 7-day 2%. `oni.usage` reads the raw dict.
- `mcp` 2.x: `FastMCP` is now `mcp.server.mcpserver.MCPServer`; app via
  `.streamable_http_app()`, tools via `@server.tool()`.

2.2 Not yet spiked (done when their phase starts): `codex exec` image output, RunPod SDK,
Langfuse instrumentor, ElevenLabs client tools vs webhook, the Anthropic subscription-terms
re-read. The terms question stays open; see PLAN.md "Caveats".

## 3. A2 core: policy, stores, engine (2026-12-14)

3.1 `oni.policy`: pure taint/gate rules. Clean turns run unguarded; sends always ask;
tainted turns gate spend, shell and writes outside the scratch dir. Vault never taints.
3.2 `oni.threads` (Oni-owned transcript + engine session id), `oni.approvals` (broker with
timeout auto-deny), `oni.spend` (ledger, fail-closed monthly cap, idempotent job ids),
`oni.usage` (background deferral at >=70% of a window).
3.3 `oni.engine.claude`: isolated options, researcher quarantine subagent (main agent is
denied the web by both a PreToolUse hook and `can_use_tool`), billing guard (stops the turn
if the init message shows an API key won over the login), rate-limit classification,
session resume with transcript replay when the session is lost or the engine changed.
3.4 Tests run against a scripted fake SDK client that drives the real hook/permission
callbacks: 34 passing. These prove the logic, not the live CLI; the live end-to-end run
comes with the server (A2 later steps).

# Oni

A personal AI assistant built on the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/python),
running on a Claude subscription instead of a pay-per-token API key. Oni can search and
write to an Obsidian-style note vault, drive Codex for images and coding, and use
ElevenLabs and RunPod as tools, with a dashboard, an iPhone client and a terminal CLI
on top.

> Status: early build (v2); see "What works" below for exactly what is verified. The LangGraph-based v1 lives in
> [`Mohit-pjcts/assistant`](https://github.com/Mohit-pjcts/assistant). See `PLAN.md`
> for the architecture and phase list and `STEPS.md` for the build log.

## Architecture

```
dashboard / iPhone / `oni chat` ──HTTP+SSE──► oni backend (FastAPI)
                                               ├─ thread store (Oni-owned transcript, SQLite WAL)
                                               ├─ engine adapter: Claude Agent SDK
                                               │    hooks: taint gate · can_use_tool: approvals
                                               └─ approvals (pending gates → click)
oni-tools MCP server (127.0.0.1, streamable HTTP) ◄── mounted by the engine and the `oni` launcher
   vault · facts · codex · elevenlabs · runpod · media · notify_me
```

Why a standalone tool server: the same tools serve the dashboard, the plain-terminal
`oni` launcher and, later, a Codex engine for failover when Claude limits are hit.

## Quick start

```bash
uv venv --python 3.12 && uv pip install -e ".[dev]"
cp .env.example .env          # fill in keys; leave ANTHROPIC_API_KEY empty
claude auth status            # must show authMethod claude.ai
oni-tools                     # tool server on 127.0.0.1
oni-server                    # backend API
oni chat                      # terminal client
oni launch                    # or: plain Claude Code with Oni's tools, persona and taint gate
cd dashboard && npm install && npm run dev    # web dashboard on :5173
```

## What works (and how it was checked)

| Capability | State |
|---|---|
| Subscription engine, taint gate, quarantine web reader, approvals | live-verified end to end (`scripts/live_e2e.py`) |
| Vault: hybrid search with cited paths, write-back, authorship rules | unit-tested; live search verified |
| Codex image / coding / review tools | live-verified (`scripts/live_codex.py`) |
| Backend API + `oni chat` / `oni launch` | tested; chat path live-verified, `oni launch` flags checked against `claude --help` only |
| Dashboard | client + reducer live-verified against the backend; page not yet viewed in a browser |
| ElevenLabs, RunPod tools | mocked-HTTP tests only; no live provider calls yet |
| Not built yet | life-admin (Gmail/Calendar), Mac/Stage, iPhone app, automations, proactive brief, Codex failover engine |

## Safety model in one paragraph

Max capability by default, with prompt-injection defense instead of blanket prompts:
untrusted content is read by tool-less quarantine subagents, and any turn that still
sees raw untrusted content is *tainted*, so outbound or irreversible actions wait for
one click. Paid work is capped (RunPod $20/month, ElevenLabs plan credits only).

## Layout

| Path | What |
|---|---|
| `src/oni/` | the package (engine, tools, threads, server, CLI) |
| `docs/adr/` | architecture decisions |
| `CONTEXT.md` | domain glossary |
| `spikes/` | throwaway scripts that verify installed SDK behavior |
| `evals/` | recall and behavior evals (private question sets are gitignored) |

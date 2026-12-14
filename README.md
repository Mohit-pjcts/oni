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
   vault · board · gmail/calendar · mac · stage · phone · codex · elevenlabs · runpod · media · notify_me
```

The dashboard opens on a wallpaper start screen; the first message switches to a three-pane live view: a graph of
the whole Obsidian Vault (the notes Oni searches and reads light up), a graph of Oni, its subagent and every tool (the
tool being called pulses), and the conversation as glass bubbles. Both graphs are fed by a display-only `GET /live`
event stream (loopback-only, no tool inputs or outputs). The chat, History and the other tabs are Oni v1's own components, talking to Oni v2 through a thin client (`dashboard/src/lib/api.ts`). Not ported: v1's Claude Code tab (Oni v2 has no such delegate), Workflows (nothing produces them) and generated UI.

Why a standalone tool server: the same tools serve the dashboard, the plain-terminal
`oni` launcher and, later, a Codex engine for failover when Claude limits are hit.

## Quick start

```bash
uv venv --python 3.12 && uv pip install -e ".[dev,semantic]"   # semantic = local MiniLM for Vault search
cp .env.example .env          # fill in keys; leave ANTHROPIC_API_KEY empty
claude auth status            # must show authMethod claude.ai
oni-tools                     # tool server on 127.0.0.1
oni-server                    # backend API
oni chat                      # terminal client
oni launch                    # or: plain Claude Code with Oni's tools, persona and taint gate
cd dashboard && npm install && npm run dev    # web dashboard on :5173
cd dashboard && npm run build:served          # the backend then serves it at :8765 (phone PWA over Tailscale)
```

## What works (and how it was checked)

| Capability | State |
|---|---|
| Subscription engine, taint gate, quarantine web reader, approvals | live-verified end to end (`scripts/live_e2e.py`, 9 checks) |
| Vault: hybrid search (bge-small + BM25, cross-encoder rerank for question-like queries; all local), cited paths, write-back, authorship rules | live-verified, ~40 ms per search. The right note is within the 10 results returned 98% of the time on 47 questions mined from real v1 usage, 98% on 47 and 100% on 26 self-written ones (`python -m evals.vault_recall`). Weaker: the right note is FIRST only 38% of the time on real keyword-style queries (79% on self-written questions). Flags LOW CONFIDENCE when nothing clearly answers. Needs `.[semantic]` |
| Codex image / coding / review tools | live-verified (`scripts/live_codex.py`) |
| Codex failover engine (read-mostly fallback) | live-verified with a *simulated* Claude limit (`scripts/live_failover.py`); a real limit not yet hit |
| Board (kanban) and Calendar: Oni edits them through tools, Mohit edits by hand, both see each other's changes | tool and endpoint tests; Oni's `schedule_*` calendar tools not yet run live through the model |
| Memory = the Vault only (no facts store, no review queue): Oni writes durable things back as it hears them, and a quiet-time Haiku memory pass reads only Mohit's and Oni's messages and saves what was missed | live-verified: "remember I prefer oat milk" in the dashboard chat, recalled from a brand-new thread with the note cited; the memory pass ran, found it already saved, wrote nothing |
| Automations (pre-approved sends to exact recipients) and the opt-in daily brief | live-verified permissions with a fake send tool (`scripts/live_background.py`); brief not run against real Gmail/Calendar |
| Mac tools (Music, Reminders, Notes, Calendar, iMessage, Photos, Contacts, Shortcuts) | read-only calls live; sends/writes mocked |
| Gmail + Google Calendar | fake-bridge tests; live OAuth tokens expired, needs re-auth |
| Stage client (Backstage, Onstage, iPhone, forms) | live against the real Stage: status, look, one Calculator run; iPhone/forms/screenshots mocked |
| Phone channel (`/phone/turn`, Shortcut actions, health sync) | live with real Claude on a throwaway stack |
| Phone UI | the dashboard served by the backend as a home-screen PWA; not viewed on a phone. The native iPhone app is not ported |
| Terminal: `oni chat`, `oni launch` | both live-verified |
| Live view: Vault graph (556 notes), agent/tool graph, glass chat, History Chat/Conversation tabs, thread drawer | verified in headless Chrome against the real backend with real turns: notes and tools light up from `/live`, approval card (stubbed approval), hover, pan. Idle cost measured at ~0 after load (zero frames drawn). Not verified: voice inside the split view, the light theme, drag/follow on a real display, how smooth it feels |
| Dashboard: v1's chat, History (Conversation with Backstage/iPhone calls linked to Stage runs, Stage, Onstage), Journal, Cost, Board, Calendar, Automations, Brief & alerts, Media + Tauri shell | reducers/client live-verified, builds; headless-Chrome render checked for the empty state at desktop and phone width only (the other tabs and a populated chat have not been looked at); Tauri app compiles but was not launched |
| ElevenLabs, RunPod tools | mocked-HTTP tests; key checks live (ElevenLabs, RunPod API, HF, Langfuse OK; RunPod S3 untested, no volume); RunPod pod calls fixed to the real API host but create/terminate not run live (billable) |
| Realtime voice (ElevenLabs agent + `ask_oni` to Oni) | live-verified: text-mode tool round trip with real Oni answers, browser session with a fake microphone, mid-call low-credit notice. NOT verified: a real human voice, the signed `Oni.app` launch (`scripts/bundle_macos_app.py`; needs your click on macOS prompts) |
| Langfuse tracing | optional, off-path tested only; no keys here |
| Not built | native iPhone app, earbud voice, generative-UI (A2UI), Workflows |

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

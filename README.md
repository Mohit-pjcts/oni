# Oni

A personal AI assistant built on the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/python),
running on a Claude subscription instead of a pay-per-token API key. Oni can search and
write to an Obsidian-style note vault, drive Codex for images and coding, and use
ElevenLabs and RunPod as tools, with a dashboard, an iPhone client and a terminal CLI
on top.

> Status: early build (v2); see "What works" below for exactly what is verified. The LangGraph-based v1 lives in
> [`Mohit-pjcts/assistant`](https://github.com/Mohit-pjcts/assistant). See
> [`docs/PLAN.md`](docs/PLAN.md) for the architecture and phase list and [`docs/STEPS.md`](docs/STEPS.md) for the build log.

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

The dashboard opens onto the conversation, the **Stream**, beside a map of the Vault: each Space is land, higher where
there are more notes, and a line shows where Oni is while it works. Press `R` to hide the map and `⌘K` to go anywhere
([dashboard/README.md](dashboard/README.md) has the rest). The Stream combines dashboard messages, Talk requests, `oni chat` and phone turns. Search or jump to a date to find an older exchange.
Expand a tool line to inspect its recorded input and output. Approvals appear beside the turn that requested them.

In **All**, Oni infers a Space from recent activity, Vault aliases and learned examples. Select a Space tab to pin
the destination and see only its messages; a click on its land does the same. Change the chip to move a queued message or re-file a finished
exchange. A running turn must be stopped first. Open **+** and the light bulb to inspect or forget learned examples.
Each Space has its own queue, Working Log and output folder. The Media view can filter across those folders.
The Stream and its controls are available on the Mac over loopback. Shortcuts use the phone endpoint.

Why a standalone tool server: the same tools serve the dashboard, the plain-terminal
`oni` launcher and Codex, which takes over when Claude is at its usage limit or signed out.

## Quick start

```bash
uv venv --python 3.12 && uv pip install -e ".[dev,semantic]"   # semantic = local MiniLM for Vault search
cp .env.example .env          # fill in keys; leave ANTHROPIC_API_KEY empty
claude auth status            # must show authMethod claude.ai
oni-tools                     # tool server on 127.0.0.1
oni-server                    # backend API
oni chat                      # route automatically, or use oni chat --space MATH9100
oni launch                    # or: plain Claude Code with Oni's tools, persona and taint gate
cd dashboard && npm install && npm run dev    # web dashboard on :5173
cd dashboard && npm run build:served          # the backend then serves it at :8765 on the Mac
```

## What works (and how it was checked)

| Capability | State |
|---|---|
| Subscription engine, taint gate, quarantine web reader, approvals | live-verified end to end (`scripts/live_e2e.py`, 9 checks) |
| Vault: hybrid search (bge-small + BM25, cross-encoder rerank for question-like queries; all local), cited paths, write-back, authorship rules | live-verified, ~40 ms per search. The right note is within the 10 results returned 98% of the time on 47 questions mined from real v1 usage, 98% on 47 and 100% on 26 self-written ones (`python -m evals.vault_recall`). Weaker: the right note is FIRST only 38% of the time on real keyword-style queries (79% on self-written questions). Flags LOW CONFIDENCE when nothing clearly answers. Needs `.[semantic]` |
| Codex image / coding / review tools | live-verified (`scripts/live_codex.py`) |
| Codex as a full second engine: same tools, prompt, approvals and taint gate; takes over at a usage limit or an expired login, for conversations, scheduled tasks, automations and the brief | live-verified on the ChatGPT plan: 7 cases of the agent eval once each at low effort (`python -m evals.agent --engine codex`: a declined send, an injected email, a web lookup, file and shell work, a restricted job, a cited Vault answer, a calendar event), and a handover after a *simulated* login expiry (`scripts/live_failover.py`). NOT verified: a real Claude limit or expiry, Talk, the phone, PDFs and pictures through Codex |
| Board (kanban) and Calendar: Oni edits them through tools, Mohit edits by hand, both see each other's changes | tool and endpoint tests; Oni's `schedule_*` calendar tools not yet run live through the model |
| Memory = the Vault only (no facts store, no review queue): Oni writes durable things back as it hears them, and a quiet-time Haiku memory pass reads only Mohit's and Oni's messages and saves what was missed | live-verified: "remember I prefer oat milk" in the dashboard chat, recalled from a brand-new thread with the note cited; the memory pass ran, found it already saved, wrote nothing |
| Automations (pre-approved sends to exact recipients) and the opt-in daily brief | live-verified permissions with a fake send tool (`scripts/live_background.py`); brief not run against real Gmail/Calendar |
| Mac tools (Music, Reminders, Notes, Calendar, iMessage, Photos, Contacts, Shortcuts) | read-only calls live; sends/writes mocked |
| Gmail + Google Calendar | fake-bridge tests; live OAuth tokens expired, needs re-auth |
| Stage client (Backstage, Onstage, iPhone, forms) | live against the real Stage: status, look, one Calculator run; iPhone/forms/screenshots mocked |
| Phone channel (`/phone/turn`, Shortcut actions, health sync) | live with real Claude on a throwaway stack |
| Phone UI | the dashboard served by the backend as a home-screen PWA; not viewed on a phone. The native iPhone app is not ported |
| Stream and Space tabs | Chrome checked routing, a simulated Stage run, inline approval, re-filing, search, date navigation, pane maximization and Media filtering. Same-Space CLI, Talk and phone requests were exercised through a temporary backend. |
| Terminal: `oni chat`, `oni launch` | both live-verified |
| ElevenLabs, RunPod tools | mocked-HTTP tests; key checks live (ElevenLabs, RunPod API, HF, Langfuse OK; RunPod S3 untested, no volume); RunPod pod calls fixed to the real API host but create/terminate not run live (billable) |
| Realtime voice (ElevenLabs agent + `ask_oni` to Oni) | live-verified: text-mode tool round trip with real Oni answers, browser session with a fake microphone, mid-call low-credit notice. NOT verified: a real human voice, the signed `Oni.app` launch (`scripts/bundle_macos_app.py`; needs your click on macOS prompts) |
| Langfuse tracing | optional, off-path tested only; no keys here |
| Not built | native iPhone app, earbud voice, generative-UI (A2UI), Workflows |

## Safety model in one paragraph

Max capability by default, with prompt-injection defense instead of blanket prompts:
untrusted content is read by tool-less quarantine subagents, and any turn that still
sees raw untrusted content is *tainted*, so outbound or irreversible actions wait for
one click. Every shell command runs in a macOS sandbox that keeps it off Oni's approvals,
records and keys (`docs/adr/0012`; what that does not stop is listed in the guide, section 7).
Paid work is capped (RunPod $20/month, ElevenLabs plan credits only).

## Layout

| Path | What |
|---|---|
| `src/oni/` | the package (engine, tools, threads, server, CLI) |
| `docs/adr/` | architecture decisions |
| `docs/ONI-GUIDE.md` | the complete A to Z guide to how Oni works |
| `docs/README.md` | the index of all documents |
| `CONTEXT.md` | domain glossary |
| `spikes/` | throwaway scripts that verify installed SDK behavior |
| `evals/` | recall and behavior evals (private question sets are gitignored) |

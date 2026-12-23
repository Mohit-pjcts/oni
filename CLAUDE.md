# Project: Oni v2

A personal AI assistant on the **Claude Agent SDK** (Claude subscription, not the
pay-per-token API), with Codex, ElevenLabs and RunPod as tools. Successor to the
LangGraph-based v1 at `~/Documents/summer26/PA` (repo `Mohit-pjcts/assistant`).
Personal project published on GitHub: code quality, structure and the README matter.
Python package `oni`, source in `src/oni/`.

## How to use this file (every session)

1. Read `docs/PLAN.md` (the approved plan: 22 numbered decisions, phases A0–A7 and B).
   Its numbered decisions are final; don't re-litigate them.
2. Work the active phase only. Log every step and decision in `docs/STEPS.md` with the why.
3. Domain vocabulary lives in `CONTEXT.md`; ADRs in `docs/adr/`.

## Git (this repo only)

Mohit authorized commits and pushes for THIS repo (2026-12-14): commit in small,
meaningful steps and push to `origin` (`Mohit-pjcts/oni`). Never force-push, never
rewrite pushed history, never commit `.env` or any key, token or personal vault
content. v1's repo (`PA`, public) keeps its own rule: ask before pushing it.
Stage lives here in `stage/` since 2026-12-23. The copy in `PA/stage` is the old one: never edit it.
Commit messages: imperative subject, a body that says why. End with the attribution
trailer from the session reminder.

## Load-bearing decisions (see docs/PLAN.md for the full list)

- **Engine:** `claude-agent-sdk` (Python) on the claude.ai subscription. The child
  environment must NOT contain `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` (a key
  always wins and forces Console billing). `oni.engine.claude` strips both.
- **One agent + subagents; tools in a standalone `oni-tools` MCP server** (streamable
  HTTP on 127.0.0.1) so the same tools serve the Claude engine, the `oni` terminal
  launcher and, later, Codex. Oni owns the transcript (`oni.threads`).
- **Permissions**. Chat, Stage, shell, apps and capped work run freely. Email and guest notifications ask.
  Outside text suspends standing email permissions. Protect Oni's own controls, code, logins and Trusted Sources.
  The final iPhone payment tap asks. See ADR 0013. Oni may change its own code through `oni.own_code` (ADR 0015).

- **Spend:** RunPod never asks but is hard-capped at $20/month (`oni.tools.runpod`
  ledger fails closed). ElevenLabs uses plan credits only, never overage.
  Mohit can switch Oni's own caps off and on in the Cost tab (`oni.caps`); never switch one yourself.
- **Loopback-only** for any endpoint exposing full tool I/O or screen contents.
- **SQLite stores use WAL mode.** Tool errors are data, not exceptions. Paid calls are
  never silently retried (idempotency key per job).
- **Secrets:** `.env` is gitignored; `.env.example` holds placeholders only.

## Verification discipline

- Check installed reality before coding against it (the spikes in `spikes/` exist
  for this; the `mcp` 2.x and `claude-agent-sdk` APIs differ from older docs).
- "Live-verified" means what was actually exercised through the running backend.
  Never mark a phase complete without live verification unless Mohit waives it.
- Unit tests use fakes and mocked HTTP; never hit paid providers in tests.
- Throwaway scripts must not touch real state (use temp dirs).

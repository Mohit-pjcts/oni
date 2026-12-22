# Oni v2 — subscription brain + Codex / ElevenLabs / RunPod + Vault upgrade

**Amendment, 2026-12-23.** ADR 0013 replaces the conflicting approval and taint rules below, including
the RunPod exception. Chat, Stage, apps, files, shell and capped work proceed after outside reads.
Taint suspends standing email permissions. Email, forwarding, calendar mail, changes to protections and the
final iPhone payment tap still ask. Programs opened through apps may run outside the shell sandbox.

Status: final merged plan (grilling session 13–14 Dec 2026 + the other AI's Vault plan,
provider plan and 80-item reel ledger). **No implementation before an exam in
mid-December.** Mohit commits/pushes; Claude Code never runs git add/commit/push.
Where the other AI's plan conflicts with a numbered decision below, the decision wins (Mohit
chose it explicitly).

## Context
Oni v1 (repo `Mohit-pjcts/assistant`, package `assistant`) runs its
brain — supervisor + 5 specialists in `assistant/supervisor.py` / `assistant/sub_agents.py` —
on LangGraph + `ChatAnthropic`, billed to the pay-per-token Console key. Mohit wants Oni on his
Claude subscription (terminal engine), keeping a UI, plus Codex, ElevenLabs and RunPod as
capabilities, and a more reliable Vault memory. Outcome: a fresh **Oni v2** repo built on the
Claude Agent SDK with an engine-agnostic seam so Codex (ChatGPT subscription) can take over
later when Claude limits hit.

## Facts verified on the Mac (13 Dec)
- `claude` 2.1.346, `claude auth status` → `authMethod: claude.ai`, **Team** plan.
  Subscription billing requires ANTHROPIC_API_KEY/ANTHROPIC_AUTH_TOKEN absent from the child env
  (pattern already in `assistant/claude_code_tool.py`).
- `codex` 0.169.0 (`/opt/homebrew/bin/codex`), "Logged in using ChatGPT"; features
  `image_generation`, `computer_use`, `browser_use` stable+enabled; `codex exec --json`,
  `-o/--output-last-message`, `--output-schema`, `-i/--image`, `codex review`, `codex app-server`.
- ElevenLabs: `assistant/voice_speak.py` TTS (eleven_flash_v2_5). Mohit is on **Starter**
  (docstring saying "free plan" is stale). ELEVENLABS_API_KEY in `.env`.
- No RunPod key/code yet. `openai` 2.45.0 in v1 venv. v1 Python agent layer ≈21k lines, 62 HTTP
  endpoints in `assistant/server.py`.
- Vault `~/Documents/OniVault` is a private git repo of its own (contains README, "Mohit —
  Agent Profile (read first)", Inbox, Write-back Log convention, PARA folders). oni-vault PR #3/#4
  are open and out of scope.
- **Policy risk:** Agent SDK on a claude.ai plan is allowed for personal use; Anthropic changed
  this repeatedly in 2026 (third-party harness ban Feb; separate programmatic pool announced, then
  paused per support article 15036540 as of 15 Jun). Re-check before building; Phase B (Codex
  brain) is the hedge.

## Decisions (all made by Mohit in the grilling session)
1. **Brain:** Claude Agent SDK (Python `claude-agent-sdk`), subscription auth.
2. **Topology:** one main Oni agent holding most tools + native SDK subagents only where
   isolation pays (research, coding, media, quarantine readers). Domain know-how in Skills.
   Kills v1's routing-blindness bug class.
3. **New repo** (GitHub `Mohit-pjcts/oni`, package `oni`). v1 frozen
   as reference and kept for daily use until v2 covers it; v1 README later points to v2.
4. **UI copied, API redesigned:** Tauri dashboard + iPhone app copied into v2 and moved to a
   cleaner session-centric API.
5. **Langfuse stays** (traces + datasets/evals) via its Claude Agent SDK OpenInference
   instrumentor. `$` cost figures become meaningless; Langfuse LLM-judge evaluators still bill an
   API key.
6. **Language:** Python + FastAPI; borrow v1 modules.
7. **Permissions = max capability + injection defense:**
   - SDK built-ins on (Bash/Read/Write/Edit/Glob/Grep/WebSearch/WebFetch), bypass-style.
   - **Quarantine:** untrusted content (web pages, emails, iMessages, other external text) read
     by tool-less subagents returning summaries/structured data.
   - **Taint gate:** PostToolUse hook marks the turn tainted when raw untrusted content reaches the
     main agent; while tainted, outbound/irreversible actions (send/post, delete, spend money incl.
     RunPod, network-egress Bash, writes outside scratch) pause for one dashboard click. Clean
     turns unguarded.
   - Message/email sends always ask.
   - **Vault reads are fully trusted** (never taint), even imported notes — Mohit's explicit call.
8. **Engine strategy: staged.**
   - Phase A: Claude SDK brain; **`oni-tools`** = one standalone long-lived MCP server
     (streamable HTTP, 127.0.0.1) holding all Oni tools; Oni owns the transcript in its thread
     store (engine-native session resume on normal turns keeps prompt cache); gates via
     `can_use_tool` + hooks; Codex used as a tool.
   - Phase B: Codex brain adapter + automatic failover on Claude rate limit, no context loss
     (one full-replay turn), Vault reachable, engine badge, Codex-side gate adapter, approval wait
     that survives MCP `tool_timeout_sec` (default 60s), Codex OTEL → Langfuse, engine A/B evals.
   - Trade-offs accepted: two transcripts to sync, per-engine event/trace adapters,
     features limited to what both engines share in Phase B.
   - Amended by Mohit (2026-12-22): Codex also takes over when Claude's login expires, and it can do everything Claude
     can, behind the same gates. This replaces the read-mostly fallback of Phase B.
9. **RunPod:** open-model media gen (ComfyUI/Flux/Wan on serverless), training/fine-tunes
   (LoRA pods), heavy compute jobs. **Never asks; hard cap $20/month**; watchdog (plain code)
   auto-terminates idle >15 min / overdue pods; live GPU spend on dashboard. Tainted turns still
   pause before spending (decision 7).
10. **ElevenLabs (Starter):** media tools (voiceover, SFX, music, voice clone/design), Scribe STT
    (vs/fallback to mlx-whisper), dubbing/transcripts, realtime voice agent.
11. **Realtime voice = fast talker + Oni as tool:** ElevenLabs agent's own fast LLM handles
    conversation; real work goes to Oni; turns land in the same Oni Thread. (Agent SDK TTFT is
    multi-second.) Prefer ElevenLabs **client tools** (executed on the tailnet device → Mac) over
    webhook/MCP tools, which would need a public URL — verify in spike.
12. **Codex as a tool:** image gen + edit (default image path before RunPod), second coding
    agent beside Claude Code, `codex review` second opinion on diffs. Not browser/computer use —
    **Stage** stays the computer-use engine.
13. **Terminal: both.** (a) `oni` launcher = plain Claude Code + oni-tools MCP + Oni skills +
    persona + taint hooks, turns mirrored into Oni Threads; (b) `oni chat` CLI client of the v2
    backend API (same brain/sessions as the dashboard).
14. **iPhone:** phone-first fallback — uses Mac v2 backend over Tailscale when reachable; falls
    back to on-device API Oni (Console key, Vault Replica only) when not.
15. **Media Library:** `~/Documents/OniMedia/` (by date/kind) + sidecar JSON per file (prompt,
    engine, cost, thread); LoRAs/models in `OniMedia/models/`; Vault Notes may link/embed;
    dashboard Media gallery. Not in the Vault.
16. **Background jobs** (memory pass, automations) run on the subscription with Haiku,
    deferring when the 5-hour window is >70% used. Watchdog is plain code.
17. **Sequencing:** thin core → new capabilities → port v1 in waves.
18. **Vault upgrade (other AI's plan) lives only in v2** (no v1 changes). Its rules are kept:
    reuse `vault_index.py`/`vault_search.py`/`obsidian_tools.py` hybrid retrieval (no second RAG
    stack/vector DB/paid embeddings), ADRs 0001–0003 preserved (ungated autonomous writes, no
    write cap), `oni: true` authorship on update/delete, `_trash/`, `_conflicts/`, reserved
    folders, related-note linking; private untracked ~20-question benchmark; don't touch
    oni-vault PR #3/#4 or vault contents as a side effect; Instinct's vault sync is separate.

19. **ElevenLabs cap:** all of Starter's monthly included credits, **never overage/top-ups**
    (fail closed). Read live balance before each generation; realtime agent ends with a spoken
    notice when credits run low. Least-privilege API key scoped to used endpoints, Mac only.
20. **Phone notifications = iMessage to yourself.** A `notify_me` tool that can ONLY message
    Mohit's own handle (exempt from the send-approval rule because the recipient is fixed).
    Used for: the proactive brief, change alerts, finished RunPod/Codex/long jobs, pending
    approvals. Needs the still-pending macOS Automation click for Messages. Duet rejected as the
    notifier (can't call Oni — remote MCP needs public HTTPS; indirect Gmail/Drive bridge only
    checks every few hours; uses Claude plan limits; regional availability caveat).
21. **Proactive brief (reinstated, was cut in v1 Phase 10):** late phase, opt-in, one read-only
    daily brief + material-change alerts via `notify_me`; opted-in sources, HKT quiet hours,
    durable dedupe (source id + status signature), citations, pause/history/delete; Haiku on the
    subscription, yielding per decision 16; nothing outbound beyond `notify_me` without approval.
22. **Phone fallback kept as-is** (decision 14 reaffirmed after the other AI flagged it):
    on-device API Oni stays as v1 has it; its reachability is Mohit's own setup, not designed
    around here.

## Adopted from the other AI's plan (compatible with the decisions above)
- Provider keys (ElevenLabs, RunPod, OpenAI if ever) live only on the Mac — never in the iOS app,
  browser JS, repo, logs or prompts. No public endpoint; Tailscale-only stays.
- Paid work: visible job status (queued / running / awaiting approval / failed / done), cancel
  path, provider + job/endpoint id shown, **no silent retries of billable calls** (idempotency
  key per paid job), never mark paid work done without a confirmed result.
- RunPod: queue-based Serverless with flex workers min=0, low max_workers, short idle/execution
  TTL, no always-on workers or persistent volumes by default; provider's default account
  ceiling is not the budget — the $20/month cap is.
- Codex usage counts against the ChatGPT plan; show usage (CLI `/status`) on the dashboard; no
  `OPENAI_API_KEY` set.
- Unit tests use fake provider executables + mocked HTTP; live verification per phase still
  required (CLAUDE.md lesson), using only approved budgets.
- Show Mac awake/offline state to phone and dashboard; prevent sleep (`caffeinate`) only while a
  long job runs.
- Inspect and preserve v1's uncommitted work (large dirty tree on `main`, Phases 33/34 active)
  before copying anything; never reset/discard.

## Saved "Ai" reels — what made it into the plan (80 items reviewed by the other AI)
- **T3 Code** (https://github.com/pingdotgg/t3code, docs https://t3.codes/docs/,
  /docs/subagents, /docs/permission-modes): UI reference for engine badge, threads, subagents,
  approval cards when porting the dashboard (A4) and for Phase B dual-engine UX. Patterns only.
- **Wan2.2 TI2V-5B** (https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B, ComfyUI guide
  https://docs.comfy.org/tutorials/video/wan/wan2_2): first RunPod video model (720p/24fps,
  24GB-class GPU) in A5.
- **HyperFrames** (https://github.com/heygen-com/hyperframes, skills already installed in this
  Claude Code) as Oni's video/composition path before any paid video stack; OpenMontage is
  AGPL — inspiration only.
- **Karpathy LLM Wiki** (https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f):
  source notes separate from a compact derived index + cited, reviewed writes — informs A3.
- ElevenLabs music as a distinct media capability (A5).
- Dashboard: durable task states, cached state/skeletons, cancel stale requests, screenshot
  regression on Oni-owned screens (A4); constrained/validated schemas for job state.
- Planner → worker → independent reviewer for coding tasks = Claude Code writes, `codex review`
  checks (decision 13); bounded concurrency, worktrees only when needed.
- Mac sleep kills local sessions → surface host availability (above).
- Murphmaxxing orchestration guide is public (https://www.murphmaxxing.com/vault/omega-agent-orchestration)
  — no comment needed. Nothing installed or commented from reels; all reel content untrusted.
- Later/optional: Echo Dot voice satellite, Handy offline dictation.

## Caveats carried as facts (not blockers, per Mohit)
- **Subscription terms:** legal/compliance page says OAuth is for ordinary Claude Code/native use
  and product developers should use API keys; the Agent SDK support article says the SDK is for
  personal agents and draws from plan limits (planned change paused as of 15 Jun). A single-user
  self-hosted app isn't explicitly decided. First item of the A1 spike: re-read both pages; Phase B
  is the hedge. Never store/expose OAuth tokens or proxy claude.ai.
- **Regions:** Anthropic's Supported Regions Policy (eff. 12 Nov 2026) does not list Hong Kong.
  Not designed around.

## Architecture (v2)
```
dashboard (Tauri) ─┐
iPhone app ────────┼─ HTTP/SSE (tailnet) ─► oni backend (FastAPI)
`oni chat` CLI ────┘                         ├─ thread store (Oni-owned transcript, WAL)
                                             ├─ engine adapter: Claude Agent SDK  [Phase B: Codex]
                                             │     hooks: taint, trace; can_use_tool: gates
                                             ├─ approvals (pending gates → dashboard click)
                                             └─ Langfuse (OpenInference instrumentor)
oni-tools MCP (127.0.0.1, long-lived) ◄─ mounted by the engine, by `oni` launcher, by codex
   vault · gmail/calendar · mac · stage · phone · board · codex · elevenlabs · runpod · media
Stage (TS service, unchanged, HTTP)      OniMedia/ (Media Library)      OniVault (git)
```
Keep v1's durable rules: loopback-only for full tool I/O and screen endpoints
(`assistant/local_only.py`), WAL for SQLite stores, idempotency for sends
(`assistant/idempotency_store.py`), tool errors as data, circuit breaker on repeated identical
failures (`assistant/circuit_breaker.py`), live visibility of background work
(`assistant/active_turns.py`, `claude_code_live.py` kill switch).

## v1 modules to borrow (paths in v1's `assistant/`)
Vault: `obsidian_tools.py`, `vault_search.py`, `vault_index.py`, `vault_sync.py` (phone bearer
sync) · Facts: `memory_store.py`, `memory_review_agent.py`, `memory_extraction.py` · Life admin:
`write_tools.py`, `calendar_tools.py`, `calendar_store.py`, `mcp_tools.py` · Mac/disk:
`mac_tools.py`, `disk_tools.py`, `tools.py` (denylist ideas) · Stage: `stage.py`,
`stage_history.py` · Phone: `phone_tools.py`, `phone_store.py` · Board/automations:
`board_store.py`, `board_tools.py`, `automation_store.py`, `workflow_store.py` · Voice:
`voice_speak.py`, `voice_io.py` (mlx-whisper) · Coding: `claude_code_tool.py`,
`claude_code_live.py`, `claude_code_sessions.py` · Infra: `thread_store.py`, `trace_store.py`,
`tool_trace.py`, `history_trace.py`, `activity_log.py`, `logging_config.py` (_TraceIdFilter
rule), `conversation_search.py`, `local_only.py`, `idempotency_store.py`, `circuit_breaker.py`,
`media_tools.py`, `a2ui.py` · Evals: `evals/vault_recall.py`, tests `tests/test_vault_*.py`,
`tests/test_obsidian_tools.py` · Clients: `dashboard/`, `ios/Oni`, `ios/OniCore`.
Do NOT borrow: `supervisor.py`, `sub_agents.py`, `agent.py`, `thinking_repair.py`,
`compaction.py` (LangGraph-specific).

## Phases (each ends with live verification, STEPS.md log, and a commit boundary for Mohit)
**A0 — Scaffold.** Repo, pyproject, `.env.example` (placeholders only), v2 `CLAUDE.md` carrying
v1's durable rules (git rules, verification discipline, STEPS/PLAN workflow, security model as
revised here), `CONTEXT.md` (copy v1 + new terms below), ADRs 0006+.
**A1 — Spike (verify installed reality before building).** claude-agent-sdk: subscription auth
with key stripped; `can_use_tool` max wait / pause semantics; hooks (PostToolUse taint, `defer`);
HTTP MCP config keys; session `resume`; how rate-limit errors and window usage surface (needed by
decision 16 and Phase B); subagent definitions; Langfuse instrumentor end-to-end. Codex:
`codex exec` image gen output location/format, `--json` event shape, MCP url config. ElevenLabs:
client tools vs webhook from iOS/web SDK. RunPod: `runpod` SDK ≥2.0 serverless + pods + cost
query.
**A2 — Core.** oni-tools MCP server; Claude engine adapter; thread store + transcript; new API
(threads, turns with SSE, approvals, events) and SSE schema; gates + taint + quarantine
subagents; Langfuse; `oni` launcher; `oni chat` CLI. Tools: Vault, Facts, web research.
**A3 — Vault upgrade** (merged plan, stages A–E): baseline with private untracked ~20 questions
(exact names/codes, paraphrases, deep headings, status vs dated history, conflicts, no-hit) →
recall@1/3/5, wrong-note, citation, write-back quality; results return relative path + heading +
snippet; section not whole-file injection; "vault" Skill + main prompt: load read-first profile,
search before personal/history/project/preference answers, retry once on miss, read source
section, cite paths, surface conflicts/stale dates, skip greetings/general/live-state; write-back
to canonical note or Inbox with date+source + one Write-back Log line, search before write, no
duplicates; re-run benchmark, Mohit reviews samples. Never claim "just like Instinct".
**A4 — Dashboard port** to the new API (chat, approvals, threads/projects, History, engine/usage
badge).
**A5 — New capabilities.** Codex tool (image gen/edit → Media Library, coding, review); ElevenLabs
(media tools, Scribe, dubbing/transcripts, realtime agent per decision 11); RunPod (serverless
media gen, LoRA pods, compute, watchdog, $20 cap); Media Library + gallery.
**A6 — Port v1 in waves.** Life admin (Gmail/Calendar, gates + voice-approval rules) →
Mac/Stage → phone channel + iPhone app (decision 14) → board, automations, generative UI,
History traces, earbud voice; background jobs (decision 16).
**A7 — Notifications + proactive brief** (decisions 20–21). `notify_me` may land earlier (A5)
so job-finished alerts work as soon as RunPod/Codex do.
**B — Codex brain + failover** (decision 8).

## Glossary additions for v2 CONTEXT.md
**Engine** (the model runtime answering a turn: Claude or Codex; avoid "model", "brain" in
code) · **Tainted turn** (a turn in which raw untrusted content reached the main agent) ·
**Quarantine reader** (tool-less subagent that reads untrusted content) · **oni-tools** (the
standalone tool server) · **Media Library** (`~/Documents/OniMedia`; avoid "vault", "workspace")
· **Failover** (engine switch on rate limit, Phase B).

## ADR candidates (hard to reverse + surprising + real trade-off)
0006 Agent SDK on subscription replaces LangGraph/Console · 0007 Engine-agnostic seam
(standalone oni-tools + Oni-owned transcript), staged Codex failover · 0008 Max-capability
permissions with taint gate + quarantine; Vault fully trusted · 0009 RunPod never-ask with $20
hard cap · 0010 phone-first fallback keeps an API-billed on-device Oni.

## Still open (small; Claude Code may default and flag)
- Langfuse prompt management in v2: default = prompts as files in repo, Langfuse for traces/evals
  only (removes v1's "edit has no effect until sync" trap); revisit if prompt A/B is wanted.
- Whether Mohit has the paid Apple Developer Program (only matters if native push is added later).

## Verification
- Per phase: real live exercise through the running v2 backend (not direct specialist scripts),
  per v1's "live-verified means what was exercised" lesson.
- A1: each spike item a throwaway script with temp paths; record results in STEPS.md.
- A2: dashboard chat turn on subscription (`claude auth status` shows claude.ai, no API usage in
  Console); a tainted turn (WebFetch a page) pauses a send; a clean turn doesn't; Langfuse trace
  shows the turn with tool spans.
- A3: same private 20 questions before/after; existing `tests/test_vault_*.py` with fake
  embeddings.
- A5: one Codex image into OniMedia with sidecar; one ElevenLabs SFX + Scribe transcript; one
  RunPod serverless job and a pod killed by the watchdog; cap enforcement test with a fake
  ledger.
- B: force a rate-limit (simulated) mid-thread → next turn answered by Codex with prior context
  and a Vault lookup.

## References
- Agent SDK Python: https://code.claude.com/docs/en/agent-sdk/python ·
  https://github.com/anthropics/claude-agent-sdk-python · hooks:
  https://code.claude.com/docs/en/agent-sdk/hooks
- Subscription use of the SDK: https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-plan
  · https://code.claude.com/docs/en/legal-and-compliance
- Langfuse: https://langfuse.com/integrations/frameworks/claude-agent-sdk ·
  https://langfuse.com/integrations/developer-tools/claude-code
- Codex MCP config: https://developers.openai.com/codex/mcp
- RunPod SDK/REST: https://docs.runpod.io/sdk/overview · https://docs.runpod.io/api-reference/openapi.json
- ElevenLabs agent tools: https://elevenlabs.io/docs/eleven-agents/customization/tools ·
  MCP https://elevenlabs.io/docs/eleven-agents/customization/tools/mcp
- Vault plan sources: oni-vault README @34502db, `evals/vault_recall.py`, ADRs 0001–0005 in
  v1's `docs/adr/`.

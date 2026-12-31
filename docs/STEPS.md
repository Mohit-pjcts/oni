# STEPS: build log

Chronological record. Numbered groups, per-entry date, the why alongside the what.

## 1. Scaffold (2026-12-14)

1.1 Planned Oni v2 in a grilling session (see `PLAN.md`): Agent SDK on the Claude
subscription, one agent + subagents, standalone `oni-tools` MCP server, taint gate +
quarantine, Codex/ElevenLabs/RunPod as tools, Vault upgrade only in v2.

1.2 Created the repository, Python 3.12 venv via uv. Installed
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

## 4. A3 Vault + oni-tools (2026-12-14)

4.1 Ported v1's Vault into `oni.vault` as a `Vault` class (root and embedder injected, no
module globals, so it is testable on a throwaway vault). Kept: ADR 0001-0003 semantics
(autonomous writes, no cap), `oni: true` authorship check on update/delete, `_trash/`,
reserved-folder exclusion, related-note links. `sentence-transformers` is now an optional
extra; without it search is BM25-only (graceful, as in v1).
4.2 Plan stage B (citations): every hit carries relative path + heading + snippet. Results are
ranked hybrid-first (a note found by both the verbatim phrase and BM25/dense comes first)
instead of v1's exact-substring-first, and capped at 10 (v1 allowed 20 substring hits, which
floods context on short queries). v1's older title+500-chars semantic pass is dropped:
chunk-level hybrid covers it (v1 measured it at recall@5 0.10-0.30).
4.3 Plan stage D (write-back): new `vault_writeback(fact, source, note)` follows the live vault
README: dated, sourced bullet in the canonical note (Inbox is newest-at-top, other notes get a
`## Updates` section) plus exactly one Write-back Log line in HKT. Skips duplicates. A target
that is not Oni-authored (or missing) redirects to the Inbox, so it can never write into a note
Mohit wrote. Checked against the real vault read-only: Inbox, README, profile and the Log all
carry `oni: true`, so the authorship rule and the README convention agree.
4.4 Bug found by the tests: `_insert_newest_first` dropped the Inbox's `- (empty ...)`
placeholder from a copy but returned the original text. Fixed. A fake embedder that mapped all
unrelated text to one vector hid/caused two false search failures; replaced with a hashed
bag-of-words + synonym-group embedder.
4.5 `oni.tools` MCP server (streamable HTTP, loopback-only): Vault tools, `notify_me`
(recipient fixed in config, never an argument), `list_media`. `oni.media` Media Library with
sidecar JSON. 56 tests.

## 5. A2 backend, CLI, and the first live end-to-end run (2026-12-14)

5.1 `oni.server`: session-centric FastAPI API (threads, detached turns over SSE with
reattach/replay via `?from=N`, approvals as resources, usage in `/health`, loopback-only
`/media`). `oni.turns`: one run per thread (409 if busy), a turn survives its client
disconnecting. `oni.client` + `oni chat`/`threads`/`health`; `oni launch` starts plain Claude
Code with the kit (oni-tools MCP, persona, researcher agent, `oni hook pre|post` for the taint
gate, billing keys removed from the child env); verified every CLI flag against `claude --help`.
Not done: mirroring terminal-launched turns into Oni Threads.
5.2 `scripts/live_e2e.py`: real oni-tools + real backend + real Claude turns (Haiku, throwaway
data dir and vault). **All six checks passed**: ran on the subscription (no billing error);
called `search_vault` over MCP; answered with the right part number and cited
`Projects/Garage Project.md`; the second turn resumed the session; asked to fetch a URL the main
agent delegated to the `researcher` subagent instead of using the web itself.
5.3 **Bug found only by the live run:** a SQLite connection created at startup was used from the
server's and the MCP tool workers' threads (`ProgrammingError: objects created in a thread can
only be used in that same thread`). 72 unit tests had passed because they never crossed
threads. Fixed with a thread-safe `oni.db.Db` (check_same_thread=False + RLock, rows fetched
under the lock); regression test added.
5.4 Observed: the model first called `read_vault_note` with `file_path` (a Read-tool habit) and
got the validation error as data, then recovered on its own. Left as is; if it recurs often,
rename the parameter. The 5-hour window rose 0.18 -> 0.28 across the run, but other sessions
draw on the same window, so that is not a clean per-run cost.

## 6. A5 Codex tools (2026-12-14)

6.1 Probed the real CLI before coding (`codex exec --json`, 0.169.0, ChatGPT login): the first
JSONL event is `thread.started{thread_id}`; plain-text warnings (an unrelated MCP server's
auth error) are interleaved on the same stream, so the parser keeps only `{`-lines; the final
answer is the last `agent_message`. Image generation uses Codex's built-in imagegen skill and
writes to `~/.codex/generated_images/<thread_id>/*.png` (1254x1254 PNG for the probe), NOT to the
working directory; the tool adopts that file into the Media Library with a sidecar (prompt,
engine, thread id).
6.2 Tools `codex_image` (generate/edit, `-i` references), `codex_run` (read-only by default,
`write=true` opts in), `codex_review` (`exec review --uncommitted|--base`). `OPENAI_API_KEY` and
`CODEX_API_KEY` are stripped from the child env so Codex can only use the ChatGPT login.
6.3 Live verification (`scripts/live_codex.py`, throwaway media dir + temp repo, through the real
MCP server): image saved with sidecar; review flagged a planted `a + b` -> `a - b` bug as P1.
`codex exec` parent flags (`-C`, `-s`) before the `review` subcommand work. 77 tests.

## 7. A5 ElevenLabs + RunPod tools, ADRs 0006-0010 (2026-12-14)

7.1 `elevenlabs_{credits,speech,sound_effect,music,transcribe}`: Starter plan, included credits
only. Every paid call first reads `/v1/user/subscription` and refuses when `balance - estimate`
would dip under a 300-credit reserve (carried from v1's `KEEP_CREDITS`), then reports the balance
after. No retries. Outputs go to the Media Library. Estimates for music (1000 credits/min) and
sound effects (40/s) are planning numbers, UNVERIFIED; the post-call balance is the truth.
Verified against mocked HTTP only (the key exists only in v1's `.env`; I did not copy it).
7.2 `runpod_{status,create_pod,terminate_pod,run_job,job_status}` + `Watchdog`: spec read from the
public OpenAPI (`rest.runpod.io/v1` for pods; `api.runpod.ai/v2/{id}/run` for serverless). Fail-closed
ledger reservation, per-pod hard deadline, 2-pod limit, real-`costPerHr` re-check, no retries,
base64 outputs saved to the Media Library. Mocked-HTTP tests cover the cap, the watchdog sweep, the
refund on early termination, a rate that breaks the cap, create failure, and job settle/no-double-count.
NOT live-verified: no RunPod key exists yet. Idle-detection is impossible via REST (see ADR 0009).
7.3 `oni-tools` process smoke-tested: starts, answers MCP `initialize` on 127.0.0.1, runs the
watchdog loop beside the server. 93 tests.
7.4 Wrote ADRs 0006-0010 (the five candidates in PLAN.md).

## 8. A4 Dashboard (2026-12-14)

8.1 Decision: NOT a literal copy of v1's dashboard (78 files, ~17k lines, mostly panels for v1-only
endpoints: board, workflows, calendar, memory, automations). Wrote a lean v2 dashboard on the same
stack (Vite + React 19 + react-markdown), plain CSS, no Tailwind/Tauri yet: thread sidebar,
streaming chat, tool-call rows, approval cards (Approve/Decline), taint banner + "Tainted turn" pill,
engine + 5h/7d usage badge (amber above the 70% background-defer line), Media Library gallery.
`timeline.ts` is a pure reducer from backend events to UI items (subagent text hidden, result text not
duplicated, tool results matched by id); `api.ts` has the SSE parser (split-anywhere, CRLF, bad-block safe).
8.2 Backend: CORS limited to loopback and Tauri origins (test: evil origin gets no header).
8.3 Verification, stated precisely: 11 vitest unit tests; `tsc --noEmit` + `vite build` clean; and
`dashboard/scripts/live-check.ts` runs the dashboard's real client and reducer against the real
backend (`scripts/dev_stack.py`, real Claude turn on the subscription): 10/10 checks (CORS preflight,
streamed events, tool row completed, answer correct, usage data, history reload, delete). NOT verified:
the rendered page. The Claude-in-Chrome extension was not connected, so no screenshot or click-through
happened. Approval cards and the media grid have only reducer/unit coverage. Tauri wrapper not done.

## 9. A6 wave 1: Mac control ported (2026-12-14)

9.1 `oni.tools.mac_tools` is a mechanical conversion of v1's `mac_tools.py` (24 tools: open_app, Music x7,
Reminders, Notes, Photos search/export, Contacts, Apple Calendar list/create/update/delete, open_url_in_brave,
Shortcuts, send/read iMessage, compose_whatsapp). Done with a script (not retyped) so the hardened
AppleScript templates are byte-identical; LangGraph `interrupt()` gates, the injected-state params and the
idempotency guard were removed, stale "supervisor pre-approval" docstring text rewritten. Each tool runs in
`asyncio.to_thread` so osascript cannot stall the tool server. `photos_export` now lands in the Media Library.
9.2 Policy: matching is now exact-or-prefix (entries ending in `_` are prefixes), so `run_shortcut` does not
catch `run_shortcut_on_phone` (ungated by Mohit's request). v1's standing rule is carried over as ALWAYS_ASK:
send_imessage, Apple calendar create/update, run_shortcut, plus the Gmail/Google Calendar write names reserved
for wave 2. Fixed a mismatch found on the way: the tainted list named `elevenlabs_generate`, which does not
exist; the real credit-spending tools `elevenlabs_speech`/`sound_effect` were ungated on a tainted turn.
9.3 Tests: v1's mac suite ported by AST transform (30 kept; gate tests dropped as their logic moved to
`test_policy.py`). 124 pass.
9.4 Live (read-only, from this environment, 2026-12-14): Music now-playing, Calendar list, Reminders list all
answered, so those Automation grants work here. NOT exercised live: iMessage send/read, Photos, Contacts,
Shortcuts, create/update/delete calendar events. Known v2 difference: the approval card for
`calendar_update_event` shows the event id and changed fields, not the read-back of the current event v1's gate
showed; the model is told to list the event first.

## 10. A6 wave 2: Gmail + Google Calendar (2026-12-14)

10.1 `oni.tools.google_tools`: oni-tools is an MCP client of v1's two Node stdio servers (Gmail-MCP-Server,
google-calendar-mcp; paths and tokens already on this Mac, only the three PATH variables go in `.env`) and
re-exposes a curated surface. Allowlist = the enforcement point: `delete_email`, `batch_*`, `report_phishing`,
`send_draft`, `manage-accounts`, raw `create-event` etc. are never registered (test asserts it). 9 Gmail reads,
`send_email`, `gmail_modify_labels`, `gmail_create/delete_filter`, 6 Calendar reads, create/update/delete event.
Carried from v1's interceptors: results capped at 10, downloads forced into scratch (and filename reduced to
its basename), 30 s per-call timeout, per-call sessions. Writes always ask and are never voice-approvable.
Email reads taint the turn (added get_thread, list_inbox_threads, get_inbox_with_threads, downloads).
10.2 Test-isolation bug found: a test reached the LIVE Gmail server (`get_settings()` loads the real `.env` and
the test patched the wrong `load_dotenv`). `conftest` now stubs `oni.config.load_dotenv` and clears every service
variable for all tests. 135 pass.
10.3 Live (`scripts/live_google.py`, read-only, no mail content read): the bridge and the Calendar server run
(`get-current-time` returned correctly) but **both OAuth tokens are expired/revoked**: Gmail `invalid_grant`,
Calendar "token invalid or expired". Needs Mohit's browser re-auth (`npm run auth` in
`~/mcp-servers/google-calendar-mcp`; the Gmail server's own auth command). So the Gmail/Calendar tools are
verified only against a fake bridge plus this live failure path, not against real data.

## 11. A6 wave 3: Board, prompt catalog (2026-12-14)

11.1 `oni.board` (SQLite WAL, refs ONI-n never reused) + `board_tools` (5 tools, ungated: local and reversible,
Mohit's v1 call) + REST `/board` + a dashboard Board tab (columns, move select, add, delete; polls every 4 s so
Oni's edits show mid-conversation). v1's A2UI rendering of the board is not ported; the tab replaces it.
Policy fix: the tainted rule `delete_` also caught `delete_board_task`; it is now the exact `delete_vault_note`.
11.2 `prompts/main.md`: rule 5 now names `vault_writeback` (it writes the log line itself) and a full tool
catalog (v1's standing lesson: a capability the prompt never names goes unused).
11.3 Live (`scripts/live_e2e.py`, now 9 checks, real Claude on the subscription): the model added a high-priority
board task and moved it; wrote "oat milk" through `vault_writeback`, which landed in Inbox + Write-back Log with
no approval needed. Observed: the model sometimes first calls with a Read-tool-style argument name
(`file_path`, `task_id`), gets the validation error as data, then retries correctly. 140 tests.

## 12. Phase B: Codex engine + failover (2026-12-14)

12.1 Probed first (real CLI 0.169.0): Codex calls oni-tools over streamable HTTP with
`-c mcp_servers.oni.url=...`; `exec` refuses every MCP call ("requires approval, but approval policy is never")
unless `mcp_servers.oni.default_tools_approval_mode="approve"`; `enabled_tools=[...]` restricts the surface;
`--ignore-user-config` drops Mohit's other Codex MCP servers but keeps ChatGPT auth; MCP events are
`item.*` of type `mcp_tool_call{server,tool,arguments,result,error,status}`.
12.2 Design decision (stated plainly): `codex exec` cannot pause for a click, so Claude's approval-card gate
cannot be ported. Failover is a deliberately *degraded read-mostly mode*: an explicit allowlist `SAFE_TOOLS`
(Vault, board, media, notify_me, email/calendar READS, Apple calendar/reminders/notes/contacts reads) and
Codex's own `workspace-write` sandbox (no network). No send/spend/delete/Mac-control tool is reachable, so there
is nothing for a taint gate to gate. Tests assert no allowlisted tool matches ALWAYS_ASK/TAINTED_ASK and every
one exists on the tool server (drift guard). `prompts/codex.md` tells it what it can't do.
12.3 `FailoverEngine`: Claude is primary; a rate-limit error is held back, an `engine_switch` event is emitted,
and the SAME turn re-runs on Codex with `user_recorded=True` (no duplicate message) and the whole transcript
replayed. A known active limit (`rejected` + future `resets_at`) skips straight to Codex. Wired into
`create_app` unless `ONI_FAILOVER=off` or codex is missing. Dashboard shows a switch banner.
12.4 Bug found on the way: the Claude engine stored a failed turn's error text ("limit reached") as an
assistant message in the transcript, which a replay would then feed to the next engine. Fixed + regression test.
12.5 Live (`scripts/live_failover.py`, real Codex + real oni-tools, throwaway state, Claude limit SIMULATED
because a real one cannot be triggered on demand): 7/7: switch emitted, failed attempt hidden, prior context
(a locker code from earlier in the thread) carried over, Vault reached from Codex over MCP, part number correct,
user message recorded once, thread owned by codex. NOT verified: a genuine Claude limit; the Codex->Claude
return on the next turn after a reset (replay path is unit-tested for Claude only through the existing
no-session replay). 149 Python + 12 dashboard tests.

## 13. Memory review queue (2026-12-14)

13.1 `facts.py` (`FactQueue`, `facts.sqlite`): `pending_facts` + per-thread `review_cursor`. Decision: v1's
separate facts table is dropped; an approved candidate is written into the Vault via `Vault.writeback`
(dated, sourced, logged, Inbox when the target isn't Oni-authored), because v2 has one long-term memory
and a second store would make recall ambiguous. Same fact is never re-proposed whatever its status.
13.2 `memory_review.py`: v1's security properties carried over and tested: the extractor sees ONLY
`role='user'` messages from `kind='chat'` threads (threads gained a `kind` column, migrated in place, so
automation/brief prompts that Oni itself generated never feed memory), via a separate tool-less Haiku call,
cap 3 per thread, cursor advances only on success, defers above 70% usage (`force` for run-now).
13.3 `scheduler.daily` (HKT, 00:00; a deferred run retries hourly) wired into the app lifespan
(`schedule_jobs=False` in tests). REST `/memory/pending`, approve, decline, `/memory/review/run-now`;
dashboard Memory tab.
13.4 Live: real Haiku on the subscription extracted two true facts from a messy transcript, ignored a
question, and an injection-shaped line inside the user's text produced nothing; a pure-question input
returned []. Residual (same as v1): a user-typed injection is, by construction, the user's words.
Not yet run: the midnight scheduler for a real night, and the end-to-end run-now through the live backend.

## 14. Unattended jobs: automations + proactive brief (2026-12-14)

14.1 `jobs.run_job` runs a prompt as a visible background Thread (`kind` automation|brief) through the normal
`TurnManager` (so it appears in the dashboard, streams, can be stopped), on Haiku, deferring when usage is
busy, and never failing over to Codex (`FailoverEngine` passes a rate-limit error through for `background`
requests: a read-mostly fallback must not do unattended work).
14.2 `automations.py` (v1 Phase 24): pre-approval is ONLY `send_imessage`/`send_email`, pinned to the exact
recipients Mohit lists (`policy.PreApproval`), and ONLY on a clean turn. Deliberate tightening vs v1: if the
automation reads an email/web page first (turn tainted) the send asks like any other, and with nobody there the
approval times out and denies; v1 let untrusted content reach a pre-approved send. Created/changed/run only via
loopback-only REST (a standing permission needs a human at the Mac, never a model tool or the tailnet). Every
run stores the oni-tools it called with arguments (the after-the-fact review) and texts Mohit's own phone.
Cost: subscription, no per-token spend; the "confirmed spend cap" rule applies to API billing, so the real cost
is rate-limit headroom, bounded by the 70% defer rule.
14.3 `brief.py` (decision 21): off by default, hour + quiet hours (HKT, wrap-midnight) configurable, a
read-only tool ALLOWLIST enforced by the gate, delivery by code (not by the model) so quiet hours and dedupe
(same text as the last delivered brief) can't be argued around, history with delete, failure recorded so a
persistent error doesn't retry every minute. NOT built: material-change alerts (second half of decision 21).
A brief that lands in quiet hours is saved, not sent later.
14.4 Bug found by the live run: the CLI auto-approves some read-only built-in tools (e.g. `echo hi`)
WITHOUT calling `can_use_tool`, so a callback-only allowlist leaked Bash. Fix: an allowlisted job gets
`tools=[]` (no built-ins at all). The same observation applies to normal turns: read-only local Bash is not
gated even when tainted (it can't send or write); network and file-writing commands do reach the gate.
14.5 Second live finding: the model's first call to a tool often uses guessed argument names (the CLI loads MCP
schemas lazily). The permission check runs before schema validation, so a send with `to`/`text` instead of
`recipient`/`message` fell through to "ask" and, unattended, timed out. Now a malformed send is DENIED with the
right argument names (`policy.SEND_ARGS`), so the model retries correctly. Also fixed: launcher hook ignored
the new `deny` kind (would have allowed); a bare-string `to` was iterated into characters in the covers check.
14.6 Live (`scripts/live_background.py`, real Claude on the subscription, throwaway state, a FAKE
`send_imessage` so nothing is really sent): 3/3. A pre-approved recipient sent with no approval (after the model
self-corrected its argument names), B an uncovered recipient asked, timed out and was denied, C a read-only job
was refused both Bash and send. NOT verified live: the brief against real Gmail/Calendar (tokens expired), the
scheduler for a real morning, a real iMessage. 177 Python tests, dashboard Background tab builds (not viewed).

## 15. Stage client (2026-12-14)

15.1 `tools/stage_tools.py` is a port of v1's `assistant/stage.py` as MCP tools over Stage's local HTTP API
(the TS service in `PA/stage` stays unchanged and is NOT copied; v2 finds it through
`~/Library/Application Support/Stage/server.json` or `STAGE_URL`): `backstage`, `stage_status`,
`stop_backstage`, `backstage_look`, `backstage_screenshot`, `onstage`, `iphone`, `iphone_confirm`,
`stop_iphone`, `form_open/read/fill/press/login`. Screenshots come back as real MCP image blocks.
15.2 Kept from v1, as Mohit decided (STEPS 156, and the saved feedback "no new safety features in Stage"):
Backstage/Onstage/iPhone/forms are NOT approval-gated; accepted risk recorded in the module docstring.
New and deliberate: everything Stage returns is screen content, so those tools TAINT the turn (a screen can
show an attacker's email). Taint does not restrict Stage itself, only spend/shell/writes/sends afterwards.
15.3 The iPhone final tap needed a redesign: v1 used `interrupt()` inside the tool, which an MCP tool cannot do.
Now `iphone` stops at the final screen and returns "needs approval"; `iphone_confirm` is ALWAYS-ASK; before the
card is shown the engine asks Stage itself what the final screen is and pins `approvalSeq` into the call
(`final_screen_input`, `PermissionResultAllow(updated_input=...)`), so the card shows Stage's state, not the
model's claim, and the approved call can only confirm that exact screen (Stage rejects a stale seq). Decline =
`stop_iphone`. The card shows the button text and details, not the screenshot (v1 showed one): a follow-up.
15.4 Dropped: v1's phone-channel branches (no waiting limits for the Shortcut; the phone app uses the same turn API)
and `clientRunId` replay-dedupe (an MCP call has no stable id; a model retry after a timeout could start a second run).
15.5 Live against the REAL Stage running on this Mac: `stage_status`, `backstage_look` error path with suggestions,
and one real Backstage run (Calculator, 15% of 80) that returned 12 in 14.8 s through the new tool. NOT verified:
screenshots/failure pictures, `onstage`, `iphone` (needs iPhone Mirroring), forms, and the approval card in the UI.
190 tests.

## 16. Phone channel (2026-12-14)

16.1 `phone.py` + `tools/phone_tools.py` + `/phone/turn` + `/phone/health-sync` (v1 Phase 21). The `*_on_phone`
tools only DESCRIBE an action (Apple lets nothing remote open an app/URL/Shortcut on the phone); in v2 the
engine emits a `phone_action` event when such a call succeeds and `/phone/turn` returns them as
`phone_actions` for the calling Shortcut to run locally, same JSON shape as v1 (`type`, `content`,
`phone_actions`), so v1's Shortcuts keep working against v2 by changing the host.
16.2 `/phone/turn` uses one standing "iPhone" thread, prepends a server-built channel marker (stripped before
memory review so Oni's own text never becomes a "fact"), and DECLINES any approval request (a Shortcut cannot
click; same as v1's text-only gates), telling Mohit it is waiting on the Mac / Oni app. Open on the tailnet
like the rest of the Mac API (ADR 0005, no new auth). NOT ported: `/phone/resume` voice approvals (no
voice-approvable gate remains in v2 except Google Calendar delete, which now simply declines from the phone).
16.3 Live (real Claude, throwaway stack via `scripts/dev_stack.py`): "open Maps on my phone" -> `open_app Maps`
action; pushed health text read back; a send request was declined and reported. Finding: the model misread a
raw UTC timestamp as "yesterday", so the health tool now reports the sync time in HKT plus "it is now ...".
197 tests. The native iPhone app (ios/Oni) is NOT ported: it needs Xcode and a device, see the final report.

## 17. Phone UI without a native app: the dashboard as a PWA (2026-12-14)

17.1 Decision: the native SwiftUI iPhone app (`PA/ios`, ~10k lines written against v1's API, and v1's Phase 33/34
work in it is uncommitted) is NOT ported. A faithful port needs Xcode sessions and an on-device check I cannot do;
building it blind would produce something I'd have to call unverified in every line. The Shortcuts phone channel
(STEPS 16) already works against v2.
17.2 What exists instead: the backend serves `dashboard/dist` from "/" when built with `npm run build:served`
(`VITE_ONI_SAME_ORIGIN=1`, relative URLs, mounted last so it never shadows an API route), with a web manifest,
apple-touch-icon and a mobile thread picker (the sidebar is hidden under 720 px). Add to Home Screen from Safari.
It is reachable only where the backend is: `ONI_SERVER_HOST` defaults to 127.0.0.1; to use it from the phone set it
to the Mac's Tailscale IP (not 0.0.0.0). Approvals are click-only from the phone, as in ADR 0005; `/media`,
`/automations` and the brief settings stay loopback-only so they are not reachable from the phone.
17.3 Verified: static serving + API-route precedence + 403 for remote clients (tests), same-origin build compiles.
NOT verified: how it renders (the Chrome extension is still not connected) or on an iPhone.

## 18. Closing wave: Tauri shell, tracing, recall eval, launcher check (2026-12-14)

18.1 `dashboard/src-tauri`: a minimal Tauri 2 shell (not v1's 327-line lib) that starts `oni-tools` and
`oni-server` only if their ports are free, opens a window on the dashboard the backend serves, and kills only the
processes it started on exit. `cargo build --release` succeeds (first attempt failed: the copied capability named
a plugin I had dropped). Not launched or bundled: running it would start servers against real state and I cannot
see the window.
18.2 `tracing.py`: optional Langfuse + OpenInference instrumentation, fully off without keys and never fatal. Only
the off/missing-package paths are tested; no keys exist here, so it has never sent a span.
18.3 `evals/vault_recall.py` (read-only): generated keyword queries + optional private `[query, expected]` file
(`evals/private/`, gitignored; `null` expected = no-hit check). Real Vault, 40 generated queries: recall@1 0.925,
@3 0.975, @5 1.0, wrong note at top 0.075, top hit has a heading 0.95. These are EASY queries (words lifted from
the note); the hand-written paraphrase / exact-code / no-hit set the plan asks for still has to be written by Mohit.
18.4 `oni launch` run for the first time: plain Claude Code with the Oni kit mounted the tool server, answered the
Vault question with a cited path, and did not use the web itself. The deny hook was not exercised live (WebFetch
was simply absent from that session's tools); it is unit-tested.
18.5 Lint: safe autofixes applied; 25 style findings remain in ported code (subprocess `check=`, unused unpacked
variables). 202 Python + 12 dashboard tests pass.

## 19. RunPod network-volume storage (2026-12-14)

19.1 RunPod's S3-compatible storage is a separate credential set from the API key (access key id `user_...`,
secret `rps_...`, datacenter, volume id as the bucket). Added placeholders and `tools/runpod_volume_tools.py`:
`runpod_volume_ls/get/put` (boto3, now in the `runpod` extra). Downloads land in the Media Library (kind by
extension, `.safetensors` = model) with the S3 source in the sidecar; uploads are confined to the Media Library and
Oni's scratch folder; keys reject `..`; transfers over `RUNPOD_S3_MAX_MB` (500) are refused. Storage is billed by
RunPod on the volume, not per call, so no Ledger entry; `runpod_` names still ask on a tainted turn.
19.2 Fake-S3 tests only (206 pass). Never run against a real volume: no S3 keys yet. Datacenter/endpoint format
follows RunPod's docs (`https://s3api-<datacenter>.runpod.io`, region = datacenter id) and is unverified here.
Not yet done: attaching the volume to pods created by `runpod_create_pod`.

## 20. Hugging Face token (2026-12-14)

20.1 `HF_TOKEN` placeholder (READ scope, Mac only). It reaches a RunPod pod ONLY when `runpod_create_pod` is called
with `with_hf_token=true` (default false), because the pod's image code can read any env var it is given; a missing
token is refused before any spend is reserved. Prompt catalog updated.
20.2 `scripts/import_hf_token.py`: value-blind importer (prints where it found a token, never the value). Looks at
`--from`, v1's `.env`, the environment, then the `huggingface-cli login` files; refuses to overwrite an existing token
or accept a non-`hf_` shape; keeps `.env` mode 600. On this Mac it found NOTHING (no token in v1's `.env`, none from
`huggingface-cli login`), so `HF_TOKEN` is still empty: Mohit must create a read token at
huggingface.co/settings/tokens and either paste it after `HF_TOKEN=` or save it to a file and run the script with `--from`.
No HF download has been exercised live.

## 21. Private recall set, semantic extra, two dashboard bugs found by rendering (2026-12-14)

21.1 Wrote `evals/private/questions.json` (gitignored): 22 hand-written paraphrase / "which note says X" / deep-fact
questions plus 3 no-answer questions, drafted from reading 12 Vault notes. `evals/vault_recall.py` gained
`--only-queries`, `--show-misses`, and a synchronous warm-up.
21.2 FOUND: the `semantic` extra was never declared in pyproject (README implied it), and `sentence-transformers` was
not installed, so Vault search had been BM25-only. Also, with a cold embedding cache the index silently stays
BM25-only until a background warm-up finishes, so a one-shot eval measured BM25 even after the install. Fixed: extra
declared and installed, `VaultIndex.warm_sync()` added, eval prints which mode it ran. The earlier "0.925 @1" figure
was BM25-only on keyword queries.
21.3 Measured (real Vault, hybrid): hand-written 25: recall@1 0.65, @3 0.83-0.87, @5 0.87, wrong note at top ~0.35;
no-answer questions: 3/3 still return results. Sweep: dense-only and BM25-only each score 0.70 @1 on the hand-written
set, so dense adds nothing there; at similarity floor 0.3 hybrid scored 0.40 @1 on keyword queries vs 0.89 BM25-only
(weak dense hits outvoted exact words). Raised `_MIN_DENSE_SIMILARITY` 0.3 -> 0.45 (generated 0.40 -> 0.61 @1, hand-written
unchanged or better). Deliberately NOT tuned further on 25 questions of my own writing. Open: a title/heading boost,
and a relevance floor so no-answer questions return nothing, are the next experiments. Mohit should read the misses
(`--show-misses`) and say which are acceptable.
21.4 Rendered the dashboard with headless Chrome against a throwaway stack (extension still not connected). Found and
fixed two real phone bugs: the thread picker never showed (its base `display:none` came after the media query), and with
zero threads the only picker option was already selected so New thread could not be chosen; the empty state now has a
button. Only the empty chat view at 1400px and 390px was looked at.
21.5 Messages Automation is already granted (real query returned services) and ONI_NOTIFY_HANDLE is set. No message sent.

## 22. Vault search rebuilt: faster, reranked, honest about "not found" (2026-12-14)

Research (web, Dec 2026): small local retrievers (bge, e5, gte, Qwen3-Embedding, EmbeddingGemma) and cross-encoder
rerankers are the current practical stack; Anthropic's "contextual retrieval" reports 35-49% fewer failed retrievals
(67% with reranking) from prepending context to chunks. Vendor benchmarks do not transfer to a personal Vault, so
everything below was measured on THIS Vault with two question sets I wrote from reading notes: a dev set (54 incl. 7
no-answer) tuned on, and a held-out set (30) looked at only at the end. Both private, gitignored.

22.1 Three tuning iterations on the old stack, all rejected or limited: (1) title-overlap signal: +2 dev questions,
keyword recall 0.67 -> 0.43; (2) demote log notes (Daily Logs etc.): no dev gain; (3) hard word-coverage floor: no-answer
false positives 1.00 -> 0.29 but paraphrase recall 0.66 -> 0.55. Word-overlap signals cannot separate "relevant" from
"merely similar", which is why a cross-encoder was the next step.
22.2 Embedders (hybrid, dev @1): MiniLM 0.66 (v1 default), bge-small 0.79, bge-base 0.72, e5-base 0.66, gte-base 0.68;
Qwen3-Embedding-0.6B stopped (600M params, too slow for a speed goal). bge-small is best AND small; keyword-salad
queries score lower with every model that is not MiniLM, which I weight less (no one asks questions that way).
Rerankers (top-15 rescore): ms-marco-MiniLM-L6 0.72 @1 at ~75 ms, mxbai-rerank-xsmall 0.64, bge-reranker-base 0.62,
bge-reranker-v2-m3 failed to load. The 22M ms-marco cross-encoder is the one that earns its time.
22.3 Shipped: bge-small + BM25 hybrid, top-10 cross-encoder rerank blended 70/30 with the hybrid rank, models preloaded
in the background at startup. `SentenceEmbedder` now encodes queries and documents separately (bge/e5 need that), cache
file per model (`vault_embeddings-<model>.npz`), `ONI_VAULT_EMBEDDER=minilm` and `ONI_VAULT_RERANK=off` to opt out.
22.4 A hard "drop everything if the reranker scores low" cutoff first looked right on dev but cost ~2 real answers on the
held-out set (and my first version had a bug returning ranks 11+ instead of nothing). Replaced by a LOW CONFIDENCE flag:
results are never dropped, the tool text tells Claude to say "not in your notes" instead of guessing.
22.5 Speed: p50 74 ms -> 17 ms (stopped re-reading all 556 files per query for the exact-phrase check, 2 s disk-freshness
window, Oni's own writes invalidate at once); with bge + rerank the full stack is p50 40 ms / p95 50 ms; first search after
startup 3 s unless preloaded. `search_vault(query, also=[...])`: the model passes up to 3 alternative phrasings, merged by
rank fusion (3 phrasings ~130 ms).
22.6 RESULT (real Vault, 47 answerable + 7 no-answer dev; 26 + 4 held-out). Rank-1 / top-3 / top-5:
  dev       0.66/0.92/0.92 -> 0.79/0.96/0.98 ; no-answer wrongly answered 100% -> 14%
  held-out  0.73/0.81/0.92 -> 0.73/0.92/1.00 ; no-answer wrongly answered 100% -> 50% (2 of 4)
  keyword-style (100 generated): @1 0.66, @5 0.92 (unchanged).
Honest read: top-3/top-5 recall clearly better, rank-1 gain only shows on the set I tuned on, and no-answer detection is
better but not solved. Not done: LLM-written chunk context (Anthropic's contextual retrieval; costs subscription
calls per chunk), a fine-tuned reranker, query rewriting inside the engine. Live (scripts/live_e2e.py, real Claude): 9/9 pass and the model passes `also` phrasings unprompted.

## 23. Tuning on real usage: the reranker was hurting keyword lookups (2026-12-14)

23.1 Mined real usage from v1 (read-only; `evals/mine_v1_usage.py`): 1,453 of Mohit's v1 messages across 214 threads
(almost all commands, very few Vault lookups: the Vault arrived late in v1), 134 recorded `search_vault` calls, and
the Daily Logs, whose entries are asks that link to the canonical note. From these I built `evals/private/real_all.json`:
47 questions with a labelled note = (a) the query Claude ran and the note it then READ, dropping vague one-word queries
and ambiguous ones; (b) Daily-Log asks rewritten as questions, expected = the note the entry links to. Caveats: only
47, labels are "the note Claude chose" not a human judgement, the log-derived ones are biased toward the log note, and
I pooled them for tuning (two halves of ~20 were too noisy), so real-set numbers are somewhat optimistic.
23.2 BASELINE ON REAL USAGE WAS MUCH WORSE than on my own questions: right note first 0.38-0.48 (mine: 0.79). My
hand-written questions were easier than real ones. Diagnostic: the right note is in the hybrid top 10 for 46/47, but
the cross-encoder pushed it DOWN for 14 and UP for 11 questions: net nothing, and it wrecked short keyword lookups
("COMP9110", "MATH9100", "COMP9110 Moodle": rank 1-2 -> 5-9). ms-marco cross-encoders are trained on natural-language
questions, not keyword lookups.
23.3 Fix: rerank only queries with >= 3 content words (`_RERANK_MIN_TOKENS`). Real top-5 0.72 -> 0.77, held-out rank-1
0.73 -> 0.77, nothing else worse.
23.4 Tried and rejected on this evidence: fuzzy title/name lookup (no measurable gain, and it fuzzy-matched course codes
to each other: removed), inbound-link prior (real rank-1 0.38 -> 0.49 but top-5 down and my sets degrade), log demotion,
title boost, rerank pool size, blend share (all within noise or trading one set for another).
23.5 RESULT, right note within the N results returned (`search_vault` returns 10, and Claude reads them all):
  real (47)      @1 0.38  @3 0.68  @5 0.77  @10 0.98
  my dev (47)    @1 0.79  @3 0.96  @5 0.98  @10 0.98
  held-out (26)  @1 0.77  @3 0.96  @5 1.00  @10 1.00
  latency on real queries: p50 37 ms, p95 42 ms.
Honest read: ORDERING within the list is weak on real keyword-style queries (rank-1 0.38), but the note is in the list
98% of the time, which is what matters for an agent that reads the results. A real rank-1 gain would need a bigger
labelled set (the Vault's own wikilink graph or a month of v2 usage logged with Claude's chosen note), or a
keyword-trained reranker. Not done.

## 24. Live key checks, RunPod host fix, Vault usage log (2026-12-14)

24.1 First live check of the provider keys (read-only, no spend, values never printed):
  ElevenLabs OK (Starter, 6,201 / 51,434 credits used) · Hugging Face OK (fine-grained token) · Langfuse OK (HTTP 200)
  · RunPod API key OK · RunPod S3 NOT TESTABLE: the account has no network volumes
  (`GET /v2/network-volumes` -> `[]`), so `RUNPOD_NETWORK_VOLUME_ID`/`RUNPOD_S3_DATACENTER` have nothing to point at.
  Creating a volume costs money, so I did not. The S3 tools stay mock-tested only.
24.2 BUG FOUND BY THE LIVE CHECK: the pod API host in `runpod_tools.py`, `rest.runpod.io/v1`, is copied from RunPod's
  own published OpenAPI file but is NXDOMAIN in public DNS (1.1.1.1 and 8.8.8.8), so every pod call would have failed.
  The official SDK (read from GitHub) uses `https://api.runpod.io/v2`, verified live with `GET /v2/pods`. Differences
  fixed: list returns `{"pods": [...]}`; create body is `image`, `gpu: {id, count}`, `disk`, `ports`, `env`; the hourly
  rate comes back as `cost` (not `costPerHr`). `RUNPOD_API_BASE_URL` overrides the host. Oni's own client now lists the
  account's real pods. Create/terminate are still only mock-tested: a real pod bills, and the watchdog only ever
  touches pods named `oni-*`, so the account's existing exited ComfyUI pod (not Oni's) is never touched.
  Lesson (again): a mocked HTTP test cannot catch a wrong hostname; only a live call did.
24.3 `oni/vault/usage_log.py` + `evals/mine_usage_log.py`: every `search_vault` (query, phrasings, ranked results,
  confidence) and every `read_vault_note` is recorded in `~/.oni/vault_usage.sqlite` (outside the repo: queries are
  personal). A read within 10 minutes of a search pairs with it = "the model judged this note the answer".
  `python -m evals.mine_usage_log` prints live stats (how often the note read next was the top hit / in the top 3 / not in
  the results at all); `--write` exports `evals/private/usage.json` for the eval harness. Logging is best-effort: a
  broken logger is swallowed (tested), never fails a search. This replaces mining v1 checkpoints with a clean, growing
  label set; tune only once it has a few hundred pairs.

## 25. Real launch, History tab, and what a populated dashboard exposed (2026-12-14)

25.1 TAURI LAUNCH, live-verified: `target/release/oni-dashboard` started `oni-tools` (8770) and `oni-server` (8765) by
  itself, `/health` answered, and the window ("Oni", 1100x760) loaded the dashboard from the backend with all tabs and the
  `claude` badge. NOT verified: the `oni launch` terminal launcher (interactive Claude Code), the signed/bundled `.app`
  (only the raw release binary was built, no `bundle/`). Side finding: SIGTERM to the app leaves its backend children
  running (cleanup only runs on a normal quit, Cmd-Q); I stopped them by pid. Worth hardening if the app is ever killed
  by the OS.
25.2 FIRST REAL TURN through that backend (subscription, real Claude): a COMP9110 late-policy question answered in ~7 s,
  correct, with the note path cited. The usage log recorded it. Its first stats were misleading: the "read" it paired was the
  standing `Agent Profile (read first)` housekeeping read, and the model had answered from search snippets without any
  answer-read. Fixed: housekeeping reads are ignored and `searches_with_no_read_after` is reported, so a snippet-answered
  search is not mistaken for a miss. Lesson: "the model read note X" is a weaker label than assumed; cited paths in the
  final answer are a better signal for a later iteration.
25.3 HISTORY TAB (the v1 History panel, rebuilt for v2): `trace_store.py` records each turn's prompt, tool calls, results
  (with latency), approvals, taint, errors and the result/cost into `traces.sqlite`, from `TurnManager._drive` (best effort,
  never changes a turn; thinking text and usage noise are not stored; any string over 4,000 chars is clipped).
  `GET /history/turns` and `GET /history/trace/{id}` are loopback-only like v1 (they expose full tool inputs); a request with
  a tailnet Host header gets 403 (tested). Dashboard: History tab with per-turn flags (failed / tainted / approvals) and
  expandable tool steps. 6 backend + 4 dashboard tests; checked in a real (headless Chrome) render of a live turn.
25.4 WHAT THE PANEL IMMEDIATELY SHOWED: on the very first traced turn, 2 of 4 tool calls failed, both model self-corrections:
  it called `read_vault_note` without the `mcp__oni__` prefix (no such tool), then passed `path` where the parameter is named
  `note`. The second is a tool-design flaw (search results label notes PATH), so `read_vault_note` now accepts `path` as a
  synonym for `note` (tested). The prefix slip is left alone: the prompt already states the prefix.
25.5 LATENT CRASH FOUND ONLY BY A POPULATED RENDER: with any thread present, the served dashboard white-screened in Chrome
  (`destroy_ is not a function`): `Chat.tsx` had an effect written as an expression whose value (`scrollIntoView`'s) React took
  as the cleanup function. Every earlier visual check was of the empty state. Fixed with braces. Lesson: render populated
  states, not just empty ones, before calling a UI checked.
25.6 Subscription usage at the time of these runs: 5-hour window 98%, 7-day 13% (`allowed_warning`; background jobs defer
  above 70% by design, PLAN decision 16). This session's own heavy use is a likely contributor.

## 26. Material-change alerts (2026-12-14)

26.1 `alerts.py` (PLAN decision 21, second half). Deliberately model-free: opted-in sources are snapshotted by plain code and
  diffed against what was last seen, so it costs no tokens, event text cannot steer it (it only ever builds a short
  message to Mohit's own handle via `notify_me`'s Notifier), and de-duplication is durable (`alerts.sqlite`, key = item
  id + signature). Material = new event, changed event (title/time/place), a still-future event that was removed, and a
  heads-up N minutes before a start (default 30, once per event). The first check after enabling only records a baseline
  (no alert storm; re-enabling re-baselines). Quiet hours HOLD alerts and release them afterwards, dropping any whose
  event has already passed. A failed send is retried next pass, not lost. Off by default; ticker every 5 min.
26.2 Source: Apple Calendar only (Gmail and Google Calendar are parked by Mohit; Reminders output format is unparsed).
  Calendar display dates are locale text, parsed with a tolerant regex ("15 December 2026 at 09:30"); an unparseable date
  just disables the time-based alerts for that event. API: `GET /alerts`, loopback-only `PATCH /alerts`,
  `POST /alerts/check-now`, `DELETE /alerts/history`. Dashboard: a "Change alerts" section in the Background tab.
26.3 Verified: 6 tests (parse, baseline-then-new/changed/removed once each, heads-up once, quiet-hours hold/release/drop,
  retry, off, API + loopback). Live: a real Calendar.app read through the service gave a baseline, then no repeat.
  NOT verified: an actual iMessage send (needs the macOS Messages Automation grant; deliberately not triggered) and a
  real event being added/changed while enabled. Calendar was empty for the next 2 days when checked.

## 27. Realtime voice agent (2026-12-14)

27.1 Agent created in Mohit's ElevenLabs account by `scripts/create_voice_agent.py` (idempotent; writes the non-secret
  `ELEVENLABS_AGENT_ID` to `.env`): a calm British voice chosen by Mohit, TTS
  `eleven_flash_v2`, auth ON (a conversation can only start from a signed URL, which only this backend can mint),
  10-minute cap, one client tool `ask_oni`. Left unset, ElevenLabs silently defaulted the LLM to `deepseek-v41-flash`; that
  LLM reads Oni's spoken answers (which can contain Vault content), so it is pinned to `claude-haiku-5-5` (fast, Anthropic,
  not deprecated, chosen from the account's live model list).
27.2 Backend (`voice.py`, loopback-only like History): `GET /voice/session` checks the credit balance (fail closed below
  `ONI_VOICE_MIN_CREDITS`, default 3000; never overage, PLAN decision 19) and returns a signed URL plus the single "Voice"
  thread id; `POST /voice/ask` is the `ask_oni` tool: it runs the request as a normal Oni turn in that thread (so it appears in
  History, uses the same tools, taint gate and approvals) and returns a short answer; a request is told to answer in at most
  three plain spoken sentences. Approval needed -> returns "look at the screen" (the dashboard has no voice approval path);
  slow -> "still running". 4 tests: signed session, one reused thread, low credits / no agent / tailnet host refused, ask
  runs a turn visible in History, slow and gated turns.
27.3 Dashboard: a Voice tab (`@elevenlabs/client` 1.42.0, ElevenLabs' own package) with start/stop, speaking/listening
  state, transcript and credits at start. `ask_oni` runs in the browser and calls this Mac's loopback backend: no public URL.
27.4 LIVE-VERIFIED (text mode, real agent, real Oni): a signed session opened, the agent greeted, said "Let me check.", called
  `ask_oni`, the backend ran a real Oni turn that read the Vault, and the agent answered aloud-style in ~10-14 s total
  (e.g. COMP9110 late policy; Moodle page). A short text session cost ~31 credits.
27.5 NOT VERIFIED, plainly: (a) anything involving the microphone or audio playback: this environment has no mic, so the
  Voice tab was typechecked and built but never rendered or clicked; (b) the Tauri app: the raw release binary has no
  microphone usage description/entitlement, so its webview will likely be refused the mic; use Brave/Chrome at
  `http://127.0.0.1:8765` until the app is bundled with `NSMicrophoneUsageDescription`; (c) an approval arriving mid-call;
  (d) the plan's "spoken notice when credits run low during a call": only the start-of-session refusal exists.
  `npm install` reported audit warnings that were not reviewed.

## 28. Voice: browser mic path, mid-call credit notice, signed app bundle (2026-12-14)

28.1 BROWSER PATH LIVE-VERIFIED with Chrome's fake microphone (`--use-fake-device-for-media-stream`) against the real agent:
  clicking Start in the real Voice tab opened a signed session, the transcript showed the agent's greeting, the UI went to
  "listening", and the fake mic's beep was heard by the agent as silence/noise ("Hey, are you still there?"). So mic
  capture, the WebSocket, audio worklets and the greeting all work in a real browser. NOT covered: a real human voice
  (the fake device cannot speak), so speech recognition quality and the spoken `ask_oni` round trip over audio are still
  only verified in text mode (STEPS 27.4).
28.2 MID-CALL LOW-CREDIT NOTICE (the plan's missing piece): `GET /voice/credits` (loopback-only) + the Voice tab polls it every
  30 s during a call; the first time the balance is below the floor it sends the agent a system note and ends the call 12 s
  later. Live-verified by faking only the poll to "low": the real agent said "Heads up, your voice credits are almost used
  up. Goodbye, Mohit." and the call ended by itself. Logic is a tested pure function (`voice.ts`).
28.3 `scripts/bundle_macos_app.py` assembles `Oni.app` around the release binary (the Tauri CLI is not installed): Info.plist
  with NSMicrophoneUsageDescription and NSDocumentsFolderUsageDescription, icon, ad-hoc signature with the audio-input
  entitlement; plist lint and `codesign --verify --strict` pass. NOT launched or installed on purpose: first launch shows
  macOS prompts (microphone, Documents folder) that need a human click, and v1 learned that a fresh ad-hoc bundle
  re-prompts. Unknown until launched: whether Tauri's webview forwards the mic request on macOS.
28.4 `npm audit`: 3 findings (vitest, tinypool; 2 critical, 1 moderate), all dev/test tooling; `npm audit --omit=dev` finds 0
  in what ships. Not "fixed" because the fix is a vitest major upgrade for no runtime benefit.
28.5 Claude in Chrome was requested but the extension reported "not connected", so every visual check this session used
  headless Chrome with a throwaway profile (CDP), not Mohit's real browser.

## 29. Voice feedback from the first real call (2026-12-14)

29.1 Mohit's report: voice "kinda slow", "not crisp", and it named a course Mohit said they are not taking.
29.2 THAT ANSWER WAS FAITHFUL TO THE VAULT, not a hallucination: the History trace shows Oni searched, read the end-of-term
  status note (which lists the course) and answered from that. Whether the NOTE is wrong is Mohit's to say; nothing changed.
29.3 SLOWNESS, measured from the traces (not guessed): Oni's side took 7-8.5 s per voice turn, with a wasted failed tool call
  (bare `read_vault_note`, "No such tool") in EVERY traced turn, plus other argument-name guesses (`file_path`, `also` as a
  string). Fixes: (a) prompt now states the full `mcp__oni__` name rule, (b) `read_vault_note` accepts `path`/`file_path`,
  `search_vault` accepts a lone string for `also`, (c) the agent's turn-taking is set eager + speculative. Haiku vs Sonnet for
  voice turns was benchmarked and made NO difference (10.4/5.3/7.3 s vs 10.4/4.9/7.3 s on fresh threads), so Sonnet stays;
  `ONI_VOICE_MODEL` can override. Result: fresh start 7.4 s (was 8.5-10.4), follow-ups 4.7-5.2 s, 0 failed calls.
29.4 A BENCHMARK TRAP: the first comparison showed ~3 s because the long-lived Voice thread resumed its session and answered
  with ZERO tool calls from earlier in the conversation. That is also a correctness risk (tomorrow's date repeated a day later),
  so voice requests now say: look facts up fresh, do not repeat earlier answers, at most one search and one read.
29.5 NOT CRISP: the agent's audio defaulted to 16 kHz; now `pcm_44100`, and speech `speed` 1.1 (both set in
  `scripts/create_voice_agent.py`, applied to the live agent, a browser session with the new format connects cleanly).
  Audio QUALITY itself cannot be judged by me (no ears); if still not crisp, next try is TTS model `eleven_turbo_v2`
  (higher quality than flash, slightly slower) or the stability/similarity settings.

## 30. Voice changed (2026-12-14)

30.1 Mohit chose another voice from the Voice Library. It was NOT on his account (a Voice Library voice:
  "Jessica - Playful, Bright, Warm", American, conversational, free-plan allowed), so it was added to his voices through the
  API (uses one of his custom-voice slots; removable in ElevenLabs), the live agent was switched to it, and the script's
  default voice is now that one. A call already in progress keeps
  the old voice; a new call uses the new one. Not listened to by me (no ears).

## 31. Voice speed (2026-12-14)

31.1 With the Jessica voice, 1.1x was "a little too fast". Mohit first asked for 70% of that (0.77x), then changed his mind and said
  "just make it 1x", so speed is 1.0 (the voice's natural pace), applied to the live agent and as the script default.
31.2 Slip worth recording: the interrupted 0.77 command had already edited the script, so my follow-up edit failed its check, and the
  commit titled "speed back to 1.0x" actually still said 0.77 (live agent too). Caught by reading the live agent back, fixed in the
  next commit; pushed history was not rewritten.

## 32. Frontend redesign: wallpaper start screen, then a live three-pane view (2026-12-14)

32.1 ASK: build on the v1 look; start on the wallpaper; once a conversation starts show A (Vault graph, which notes Oni is
  looking at), B (graph of agents and tools, which one is working) and C (glass bubbles). History gets a "Chat" tab left of
  "Conversation". Decided in a grilling session: port the whole v1 shell (Tailwind/shadcn tokens, nav rail, wallpaper, History
  tabs); skip v1 panels with no v2 backend; only the nav rail stays visible, threads become a drawer; the voice panel is
  gone, the mic lives in the composer and spoken turns appear as bubbles; graphs: whole Vault always visible, every tool its own
  node clustered by toolbox, clicking a note opens it in Obsidian (`obsidian://open?path=`).
32.2 OBSIDIAN CODE NOT COPIED, deliberately: Obsidian.app's app.js is proprietary, minified, and tied to its own plugin API
  (copying it would also be a licence problem), so it was used only as a reference for feel. The graphs use d3-force (layout) and
  PixiJS (WebGL).
32.3 COMPUTE ("Obsidian doesn't rev up my computer"): layout runs once in a Web Worker (388 ms for the real graph) and is cached
  by graph version; the renderer draws on demand, never on a 60 fps timer. Measured (headless Chrome, real backend): zero frames
  and ~0% CPU idle, ~30 fps only while something pulses, slow fades ~10 fps. Three things mattered, found by measuring:
  (a) Pixi starts THREE 60 fps tickers (app, shared, system), all stopped now; (b) `backdrop-filter` blur over the page costs the
  compositor every frame, so big panels, bubbles, chips and the thread rail are opaque tints instead (the drawer keeps its blur);
  (c) a steady glow is drawn once, not re-animated. First ~15 s after load costs a few % (layout, shader compile): one-time.
32.4 BACKEND: `GET /vault/graph` (notes + wikilink edges, cached), `GET /agents/graph` (116 nodes recorded from the real tool
  registrations), `GET /live` (SSE of display-only events from every thread, `vault_touch` derived from search/read tool outputs;
  all three loopback-only). BUG FOUND LIVE: oni-tools wraps a tool's string as `{"result": "..."}`, so the first `vault_touch`
  parser saw nothing; unwrapped in `activity.result_text` with a regression test using the real envelope.
32.5 SMALLER BUGS caught visually: the drawer's own `blur` class collided with Tailwind's `blur` utility (blurred its text);
  synthetic pointer events threw in `setPointerCapture`; the agent pane's labels overlapped until per-link layout distances were
  set per kind (supervisor->toolbox long, toolbox->tool short).
32.6 TESTS: 251 backend (9 new in `tests/test_live_graph.py`), 26 frontend, `tsc` clean, `npm audit --omit=dev` 0 findings.
  Test threads created by the checks were deleted; three throwaway `/voice/ask` turns ("Where is the COMP9110 Moodle page?")
  remain in the real Voice thread and in History.
32.7 NOT VERIFIED: voice inside the split view (needs a mic and spends ElevenLabs credits), the light theme, node drag and the
  "follow Oni" takeover on a real display, the Tauri `Oni.app` rebuild, and, above all, how it FEELS: smoothness on his display is
  his call. The approval card was checked with a stubbed approval response, not a real gate.

## 33. Graph feedback: motion, buttons, spacing (2026-12-14)

33.1 FEEDBACK (screenshot): nodes and links never move; the expand and "watch" buttons do nothing; it feels cramped.
33.2 CAUSES, all mine: (a) a resting graph was deliberately fully static, and the only physics was on drag (which DOES work: checked with real
  mouse events); (b) the "expand" icon was really a re-fit button, which does nothing on an already-fitted graph, and "follow" only flipped
  a flag with no visible state; (c) two unlinked notes drifted far out and, because fit used the full bounding box, shrank the whole graph;
  layout was also tight and agent labels overlapped.
33.3 FIXES: the graphs now unfold from a bunched start when the split view opens, drift gently and ripple (neighbours are shoved when a note is
  read or a tool is called) while any turn is running, and go completely still afterwards (frames stop; verified: 0 movement, 0 frames at rest;
  ~9-15 units average drift on a ~900-wide graph during a turn). The physics is driven by hand from the frame loop (~20 fps), not a timer.
  Buttons: Fit (own icon), real Full screen per graph (Esc restores; hidden panes stay mounted), and Follow now reads "following Oni" /
  "follow Oni", glides to the last note on toggle-on, and works in the agent graph too (zooms to the tool in use, refits when the turn ends).
  Roomier: longer links and stronger repulsion, centring pull weaker along the pane's long side (aspect-aware), fit ignores the outer 1%,
  labels skip any position another label already holds, and a resize refits unless the user took the camera.
33.4 COST, measured (headless Chrome, software rendering, so an upper bound): idle = 0 frames; during a turn ~17% of the page's main thread
  (physics 1.4 ms + redraw 1.2 ms per frame on the Vault graph, ~0.5 ms on the agent graph, ~20 fps); back to ~0 about 3 s after the turn ends.
  The trade-off is explicit: motion only while Oni works. A permanent idle drift would cost that same ~17% all the time.
33.5 NOT VERIFIED: how the motion feels on his display. Maximize and follow were clicked in headless Chrome; the light theme still not looked at.

## 34. Backstage: why a draft was SENT, and the fixes (2026-12-14)

34.1 TURN READ (History trace, last Backstage use): "draft a WhatsApp message to Ingrid, don't send". Three Backstage runs, 2 minutes: run 1 and 2
  FAILED (stalled, low_confidence), run 3 reported "stalled" on its typing task. The message had been SENT to Ingrid (one check mark); Oni
  noticed it afterwards from a screenshot, not from Stage.
34.2 ROOT CAUSE, from Stage's own step log (`stage/runs/<run>/steps.jsonl`): in run 3 the typing step logged `type "..." into 'Compose message',
  then pressed Send`. Stage presses Send after typing into a message field only if `sendIntent(goal)` is true. Oni's goal ended "Do NOT press
  Enter, Return, send or the microphone." `negatedAt` splits the clause at commas, so the "NOT" never reached "send", and `sendIntent` read an
  order to send. Reproduced offline (3 phrasings misread, 5 fine). After sending, the agent saw an unchanged screen and kept "skipping: already
  typed", ended "stalled", and said nothing about having sent: a failed run that had done the irreversible thing.
34.3 WHY RUNS 1-2 FAILED: Stage blocks typing into a message field unless the goal asks to SEND (`loop.ts` "message field and the goal does not
  ask to send anything"), so a pure draft is impossible through Backstage. NOT changed (guards stay; saved feedback: no guard changes in Stage unasked).
  The draft capability already existed elsewhere: `compose_whatsapp` (WhatsApp's own `whatsapp://send?phone&text`, cannot send). Oni just didn't
  know to prefer it.
34.4 FIXES. (a) Stage `src/compile.ts` `negatedAt`: a negation now carries across a comma/"or" list of short action items ("do NOT press Enter,
  Return, send or ..." / "never send, post or submit it"), while "don't wait, send hi to Sam" and "do not press Enter and send hi" still send. A
  tiny edit in the v1 tree's WORKING copy (uncommitted, his to commit); new test file `stage/tests/negation.test.ts` (11 cases); whole Stage suite 288 pass.
  Takes effect when Stage is restarted (it runs `bun run src/main.ts`, no watch; I did not restart it, it's his process).
  (b) Oni prompt: drafts go through `contacts_search` + `compose_whatsapp`; never `backstage` to type a draft; `backstage_look` before any retry
  of a failed run; keep each task one concrete step. (c) Failure hints for stalled / step_limit / low_confidence now say the run may have acted
  before it stopped: look first. Tests added (253 backend pass).
34.5 NOT DONE / NOT VERIFIED: no live run (a real run would type into a real chat; not approved). The fix is proven on the exact goal text offline, not
  by a live WhatsApp run. Stage still has no "this task sent something" field in its result, so a failed run can still hide an action; the hint is
  the mitigation. Slowness (~25-40 s per run) was not touched.

## 35. Memory is the Vault only; v1's chat, History and tabs ported; Board and Calendar under Oni's control (2026-12-14)

35.1 ASK: "copy the chat ui, conversation ui exactly from oni v1, include stage (backstage and onstage) calls in the conversation, remove memory,
  anything Oni needs should come from the Vault, get the other tabs, not Claude Code." Clarified: removing memory must NOT make Oni dumber (it should
  still remember what matters, via the Vault plan), and the Board and Calendar must be under Oni's control AND hand-editable.
35.2 MEMORY REMOVED. Deleted `facts.py`, `memory_review.py`, their tests, the `/memory/*` endpoints, the daily review job and the Memory tab. Memory is
  now the Vault alone: rule 5 of the prompt and `vault_writeback` (dated, cited, deduplicated, logged) already existed from A3. New safety net
  `writeback_sweep.py`: once a chat has been quiet for 90 s, a Haiku "memory pass" (`run_job`, kind `sweep`, defers above 70% usage) reads ONLY
  Mohit's and Oni's messages (never tool or web output), skips any conversation where a turn was tainted, may call only `search_vault` and
  `vault_writeback`, and writes missed durable facts straight into the Vault (ungated, per ADRs 0001-0003). A per-thread cursor means nothing is swept twice; conversations
  that existed at first start are baselined, not mined. Sweep, brief and automation threads are now hidden from `/threads`.
35.3 PORT. v1's `ChatPanel`, `InterruptGate`, History (Conversation / Stage / Onstage), Journal, Cost, Board, Calendar and Automations components were
  copied unchanged; `dashboard/src/lib/api.ts` is a thin client with v1's shapes answered by v2's endpoints (thread ids, `POST /threads/{id}/turns`
  SSE, approvals via `/approvals/{id}`). `ChatPanel` is mounted once through a portal that moves between the home screen and the split view's chat
  pane, so a stream survives the switch. Not ported: Claude Code tab (no such delegate in v2), Workflows (nothing produces them), generated UI.
  Automations: v1's panel over v2's model is lossy (hour is parsed from the trigger text; no "Run now").
35.4 NEW BACKEND (loopback-only like `/history/*`): `GET /history/trace` (v1's per-conversation trace: tool calls joined with results; a Backstage/iPhone
  call carries its Stage `run-...` id, parsed from the tool output, so the UI links to Stage's own step log), `/stage/runs`, `/stage/runs/{id}`,
  `/stage/onstage` (read Stage's `runs/` directory), `/diary`, `/calendar` (+ `/calendar/events`), `/cost`, `/uploads`, `/voice/transcribe`, board `position`.
  Journal = `Diary/` notes in the Vault (`diary: true`, never `oni: true`, so Oni cannot edit them); Calendar reads the semester notes plus "Calendar - Added Events".
35.5 ONI CONTROLS BOARD AND CALENDAR. Board tools already existed; new `schedule_list/add/update/delete` over the same `calendar_store` the Calendar tab uses
  (ungated: local and reversible, like the board). The prompt tells Oni he also edits by hand, so list before changing.
35.6 BUG FOUND BY THE LIVE CHECK: `calendar_store._write_added` regenerated the whole "Calendar - Added Events" note and DROPPED its `para:` frontmatter line
  (also true in v1's copy). Now it keeps the note's existing frontmatter and only bumps `updated`; regression test added. The one real write was reverted
  with `git checkout` (the Vault was otherwise clean).
35.7 VERIFIED (real backend, real Claude, headless Chrome; 258 backend tests pass, tsc clean, vitest pass):
  - every tab renders with no console errors: Chat home and split view, History/Conversation (Backstage calls for a real WhatsApp turn show with the three Stage run ids),
    Stage (real runs), Onstage (real journal), Journal (real diary), Calendar (287 real events), Cost, Board, Automations.
  - typed "remember I prefer oat milk" in the dashboard chat box: the thread was created, the stream rendered, `vault_writeback` wrote Inbox + Write-back Log
    (first call had empty args and was rejected by validation, the retry worked); a BRAND-NEW thread then answered "oat milk (Inbox.md, noted 2026-12-14)" after
    searching; the memory pass ran on that thread, searched, found it saved and wrote nothing. Test lines reverted from the Vault, test threads deleted.
  - Oni added a board card and a calendar study block through the tools; I edited both by hand through the API; Oni's next look reported my edits. Cleaned up.
  - approval gate: asked Oni to iMessage a dummy number; the ported `InterruptGate` card showed the real recipient and text, Decline resumed the same stream and Oni
    said nothing was sent (Approve not clicked: it would send). Cosmetic: the card's title is clipped at the top edge of the chat pane until scrolled.
  - benchmark (private, read-only): 63 hand-written questions recall@1 0.70 / @3 0.91 / @5 0.95, no-hit false positives 0/3; held-out 1043 generated: @5 0.92. Same band as 21.3.
35.8 NOT VERIFIED: drag-and-drop reorder in a real browser (backend `position` is tested); Calendar manual add/edit by click; the Tauri app was not rebuilt; the iPhone/phone PWA cannot reach
  the new loopback-only tabs; no real Gmail/Google Calendar. The `daily` helper in `scheduler.py` is now unused.

## 36. Stage and Onstage live in the conversation, not in tabs (2026-12-14)

36.1 ASK: no separate Stage / Onstage tabs; every Stage call, Backstage or Onstage, belongs in the conversation where it was made.
36.2 DONE. History now has no tab bar, just the conversation. A Backstage call already expanded to its Stage run (id parsed from its output; STEPS 35.4). An `onstage`
  call now expands to its journal entry (question, window, each spoken step with its drawn-shape count, model, cost): `stage_history.attach_onstage` matches Stage's
  `explain-journal.jsonl` by question text and nearest time (within 180 s) when `/history/trace` is served; Stage's journal has no link back to Oni, so this is a match, not an id.
  Removed `StageRunsList`, `OnstageList`, `fetchStageRuns`, `fetchOnstageJournal`; `OnstageEntryCard` is its own file. Backend `/stage/runs` and `/stage/onstage` stay (loopback-only).
36.3 CONSEQUENCE: Stage runs nobody asked Oni for (hotkey, Stage's own panel) and old journal entries now appear nowhere in the dashboard. They are still on disk under Stage's `runs/`.
36.4 VERIFIED: 259 backend tests (one new: matching picks the same question nearest in time, ignores other questions/tools/no-match), tsc, vitest, build. In headless Chrome:
  no tab bar; a real WhatsApp thread's Backstage call opens its real Stage run; a seeded throwaway conversation with one `onstage` call (temp data dir, real journal read-only) shows the
  Onstage entry inline. NOT verified: a live Onstage call from Oni (it screenshots the screen and speaks and draws on it; I did not trigger one).
36.5 iPhone calls carry a `phone-...` id that Stage keeps only in memory (no step log on disk), so they show their own output (summary and action count) with no expandable run.

## 37. How Oni says "Mohit": moh-hith /moʊ.hɪθ/ (2026-12-14)

37.1 ASK: pronounce "Mohit" as moh-hith, short "i" as in "hit", never "heat". Text cannot carry that; it matters wherever Oni speaks.
37.2 DONE. ElevenLabs pronunciation dictionary with an IPA phoneme rule (Mohit / mohit / MOHIT), created by `scripts/create_pronunciation_dictionary.py` (id in `.env`, placeholders in
  `.env.example`) and attached to the realtime voice agent (`create_voice_agent.py`, read back: agent model `eleven_flash_v2`, locator present). Phoneme rules only work on some models
  (docs: v4, v3, flash_v2; NOT flash_v2_5), so the `elevenlabs_speech` voiceover tool, whose default is flash_v2_5, switches to `eleven_flash_v2` + the dictionary when the text names Mohit
  (`pronunciation.apply`; English only). Tests added (the request body, the rules, the agent body).
37.3 NOT VERIFIED BY EAR: I cannot listen. The dictionary stored the rule and the agent holds it, but whether it sounds right is untested. ElevenLabs notes CMU Arpabet is more reliable than IPA on v2
  models; if it still says "heat", the next step is a CMU rule (M OW1 HH IH0 TH) in the same dictionary. The on-device iPhone voice and Apple voices are not covered.

## 38. One voice feature: v1's dictation mic removed (2026-12-14)

38.1 ASK: remove the Wispr-style voice thing carried over from v1; the single voice feature replaces it.
38.2 REMOVED: the chat composer's mic button (record in the browser, transcribe, send as a turn, read the reply aloud with the browser's speech synthesis), the Journal's
  "Dictate" button, `transcribeVoice` in the client, and the backend `POST /voice/transcribe` (+ its test; the router lost its ElevenLabs transport argument). ElevenLabs Scribe
  stays available to Oni as a tool (`elevenlabs_transcribe` for audio files); only the dashboard dictation path is gone.
38.3 THE ONE VOICE FEATURE: the realtime ElevenLabs voice agent (the floating Talk / "Start voice conversation" button), unchanged.
38.4 VERIFIED: 261 backend tests, tsc, vitest, build; headless Chrome: the composer's buttons are Send and the single voice button only; the Journal shows just Save and Delete.
  Not exercised: a live voice conversation (unchanged code path).

## 39. Spaces, step S0–S1: sweep, Space home notes, registry (2026-12-14)

Plan: `docs/plans/spaces.md`, approved by Mohit with one change: the router learns on its own
(decision 14b; it was "never self-learns"). Learned examples are listed per Space and deletable.

- **S0 sweep.** Backed up `threads.sqlite` and `traces.sqlite` to `~/.oni/backup/*-20261214-174238.sqlite`.
  Read every old conversation: the Voice thread (47 messages), "hi", and the prompts of 27 deleted threads
  (all my own speed-test questions). Nearly everything was already in the Vault. Kept: one contact detail and one
  dated line about a message. One Write-back Log line. No clutter added.
- **S1.** `space*` frontmatter on the 12 seed home notes (courses, projects and life topics); `Oni — Trusted Sources.md` (Mohit-owned: no `oni: true`).
  Fields are prefixed (`space_aliases`, not `aliases`) because Obsidian already owns `aliases:`.
- `oni/spaces.py`: `SpaceRegistry` scans Vault frontmatter, re-reads a note only when its mtime changes
  (0.1 s cold, 0.01 s warm on the real Vault); archive/reopen and create are plain-code note edits.
  `TrustedSources` parses the note; `*.uni.example` matches `uni.example` and subdomains, never `uni.example.evil.com`.
- `ThreadStore`: a `kind="space"` Thread is a hidden Space session (Space id in `project_id`); new
  columns for session taint, context size, carryover, close and log times, and per-message channel,
  turn id and `reply_to`. `stream()` reads all sessions as one timeline with Space filter, paging and an
  escaped LIKE search. Existing databases migrate in place.
- Tests: `tests/test_spaces.py` (5). Full suite 266 passed.
- Vault edits are uncommitted in the Vault repo (Mohit's to commit): 12 home notes, Ingrid, Trusted
  Sources, Write-back Log.

## 40. Spaces, steps S2–S3: Stream engine, taint by source, router that learns (2026-12-14)

- **Stream** (`oni/stream.py`): `submit` routes, records and queues a message on its Space and returns at once.
  Spaces run in parallel, one turn at a time within a Space, at most 3 turns overall. A queued message can be
  moved (chip) or cancelled; a running one cannot (Stop, then re-send). A finished one is **re-filed** without
  re-running: message and reply move to the target session, the exchange is handed to that session's next turn
  as carryover, files the turn *created* (birth time inside the turn) move between `Oni/` folders by plain code,
  and the Write-back Log gets one line when files moved.
- **Sessions**: each Space has one open hidden session. Rollover after a turn once the prompt has grown
  20k tokens **over the session's first call**. Measured live: the fixed overhead (Claude Code system prompt,
  100+ tool schemas, Oni prompt, preamble) is 22,453 tokens, so a raw 20k threshold would roll every turn.
  A fresh session gets a preamble: Space brief, home note, working folder, Working Log "Now", last 4 exchanges.
- **Working Log** (`oni/working_log.py`): Haiku writes `{now, log}` JSON, plain code writes the note
  (`log_of:` frontmatter, never `space:`). Written at rollover, after 2 idle hours (10-minute ticker), on archive;
  defers above 70% usage. Live: real Haiku wrote a correct log for the MATH9100 test session in 5.1 s (temp Vault).
- **Engine**: `TurnRequest` gained space, cwd, preamble, channel, turn id, user message id. The Space's
  `Oni/` folder is the cwd; an `X-Oni-Space` header (id only) lets oni-tools file media under
  `<files>/Oni/media/` from its own registry (verified over real HTTP: unknown ids fall back to OniMedia).
  Replays never include messages still queued behind the current one.
- **Taint by source** (decisions 18–20): Stage screen reads no longer taint; `fetch_web`/`browse_` taint
  unless the site is trusted; `read_imessages` by name is trusted (names resolve only through Contacts), raw
  numbers taint; email taints unless every `From:` is a trusted sender. Taint lives on the session until
  rollover or Untaint. Taint-only approvals carry `taint_only`, which Untaint releases; sends never are.
  Every Space's `Oni/` folder counts like scratch for writes.
- **Router** (`oni/router.py`): pinned, then sticky (10 min unless a strong signal elsewhere), then local
  (id/alias phrase = 1.0; bge-small against Space profiles **plus the titles of the notes in the Space's Vault
  folder**; learned examples), then Haiku only for close or middling calls. **Learns on its own**: pins and chip
  corrections become examples (recency-weighted, a later correction replaces the label), listed and deletable
  per Space. Private 40-message set (`evals/router_eval.py`): first try 26 local right / 14 to the model; with
  note titles and recalibrated thresholds 38 right, 0 wrong, 2 to the model (both genuinely ambiguous).
  "Make a space?" suggestions run in the background after queueing, never delaying a message.
- **API** (`oni/stream_routes.py`, loopback-only): `/spaces` (+ create, archive, stop, untaint, examples,
  decline), `/router/examples/{id}`, `/trusted`, `/stream` (send, page, search, correct, cancel),
  `/stream/turn/{id}`, `/stream/events` SSE. `search_conversations` tool in oni-tools.
- **Bug found live and fixed**: a turn's stream ends at its `result` event, before the engine's cleanup;
  the next queued turn in the same Space started and the old cleanup then deleted its state (reply lost its
  turn id; it would also have denied the new turn's approvals). Cleanup is now identity-checked and the Stream
  waits for the turn task. Regression test in `tests/test_engine_spaces.py`.
- Live through the real backend: alias route, file saved in `MATH9100/Oni/`, sticky resume, Space switch by
  alias, re-file to none (learned example), two back-to-back queued turns. Test file removed afterwards.
- Tests: 293 passed.

## 41. Spaces S4 — the Stream dashboard (2026-12-14)

The dashboard opens onto the split view. Panel C stays mounted across navigation. Space tabs scope graph activity,
the transcript and the composer. Users can search, jump to a local date, page in either direction, inspect traces,
handle approvals, re-file messages and forget learned examples. Stream snapshots include pending approvals and
running turn IDs so reconnecting clients can rebuild the view. A queued item moved while waiting for a global slot
must be read from its current queue when the slot opens.

Chrome mounted all three panes on 8765. Against a separate running backend with a temporary Vault, the subscription
engine and a simulated Stage service, Chrome showed an automatic tab, chip, tool line and Stage detail, re-filed
a completed exchange, searched it and jumped to a date. The first Trusted Sources edit went through without a gate.
Added a policy check and repeated the edit. Declining the inline gate left the test note intact. No real Stage
operation or ElevenLabs call was exercised. Backend 296 passed, Vitest 18 passed, TypeScript and served build passed.

## 42. Spaces S5 — channel and dashboard cutover (2026-12-14)

Talk, terminal chat and the phone endpoint submit to the Stream. Each caller follows its own queued item's
buffered run so concurrent clients cannot consume another message's reply. The spoken response hint and phone
location stay in the engine prompt. The memory pass includes Space sessions. Removed the drawer, chat panel
and History destination. Media filters by Space before applying the item limit.

Backend 297 passed, Vitest 18 passed, TypeScript and served build passed. Three simultaneous requests through
the CLI, Talk endpoint and phone endpoint on an isolated running backend produced three matching replies and
channel labels in one Space. Chrome on 8765 checked maximize/restore, draft retention across navigation, the
Media query and removal of History. No phone was connected and no voice provider session was opened.

After Mohit confirmed the cleanup, removed eight backed-up legacy threads, three test Space sessions
(messages 127–138), their trace events and three router examples. Kept the newer memory-pass job, which
was created after the sweep backup. Took pre-cleanup SQLite snapshots and verified the running backend
returned an empty Stream, no legacy chats and no learned examples.

## 43. Cost tab: subscription limits and credit balances, Langfuse estimates removed (2026-12-14)

**Why.** Oni runs on the Claude and ChatGPT subscriptions now, so the old Cost tab's dollar figures (API-price
equivalents of each turn, framed around Langfuse) no longer said anything useful. Mohit asked for the four things
that actually run out: Claude limits, Codex limits, ElevenLabs credits, RunPod credits, kept in the Cost tab.

**What.**
- `src/oni/limits.py`: one reader per provider, each failing on its own card only.
  - Claude: the engine's 5-hour/7-day window fractions (`usage.UsageTracker`).
  - Codex: the newest `rate_limits` in `~/.codex/sessions/**/rollout-*.jsonl` (`token_count` events; reads only
    the tail of the newest 8 files). Codex has no API for this; the logs are what its CLI itself writes.
  - ElevenLabs: `/v1/user/subscription` characters used/limit, tier, next reset.
  - RunPod: this month's ledger spend against `RUNPOD_MONTHLY_CAP_USD`, plus the account balance from the
    read-only GraphQL `myself { clientBalance currentSpendPerHr }` (checked live first: 200, balance about $0).
  - Remote reads cached 60 s; `GET /cost?fresh=true` bypasses the cache (the Refresh button).
- `GET /cost` returns `{claude, codex, elevenlabs, runpod, read_at}`. Removed `TraceStore.cost_windows`.
- Dashboard: `CostPanel.tsx` rewritten as four cards with usage bars (amber at 70%, red at 90%) and reset times;
  deleted `CostSummaryCard`, `CostTrace`, `RateLimitCountdown` (only the old panel used them).

**Verified.** 301 backend tests (new `tests/test_limits.py`: Codex log parsing, RunPod and ElevenLabs readers with
mocked HTTP; rewritten `/cost` test with one provider failing), 20 dashboard tests (new `CostPanel.test.tsx`),
`tsc` clean, `build:served` built. Restarted oni-server on the new code: live `/cost` returned Claude 5h 9% / 7d
34%, Codex 5h 87% / weekly 14% (Plus), ElevenLabs 35,703 of 51,434 left (Starter), RunPod $0 of $20 spent; the
served bundle contains the new panel and no Langfuse text. Not checked by eye in a browser.

**Caveat.** Codex's figures are as of its newest session log, so they lag until Codex runs again; the card shows
their age.

## 44. Spaces: finishing the plan's loose ends after S4/S5 (2026-12-14)

Checked S4 and S5 against `docs/plans/spaces.md`. Everything in the build order was done (STEPS 41-42) except
four items the plan names that no one had built. Added them:

- **Space tags on Board and Calendar** (decision 17): `board_items.space` (migrated in place on open; old
  boards keep working) and `add_board_task` records the calling turn's Space; `schedule_add` fills `course`
  with the Space id when the model gives none. The board card shows a Space chip. Both stay global lists.
  `media.current_space()` reads the same `X-Oni-Space` contextvar the media tools use.
- **"Reopen?" offer** (decision 16): `SpaceRouter.archived_mentioned` spots an archived Space named by id or
  alias; `submit` publishes `suggest_reopen`; the panel shows a card, and Reopen sets the Space active and
  re-files the message into it. Pinned messages are not second-guessed.
- **Archive suggestion** (decision 16): the All tab offers to archive an active Space unused for 30 days. Keep
  silences it for another 30 (browser-local, so a decline does not reach the server). Oni suggests, Mohit clicks.
- Left alone on purpose: the plan's "deleting older `Oni/` files while tainted asks" rule is already
  covered, since Bash and every write outside `Oni/` ask when tainted and deletion goes through Bash.

**Verified.** 305 backend tests (new: reopen offer, board tag + migration of a pre-Spaces board, tags through
the real `X-Oni-Space` header path), 22 dashboard tests (new: reopen reducer, stale-Space rule), `tsc`, lint,
`build:served`. Live, on restarted oni-tools and oni-server: one real turn pinned to Oni asked for a board
task; the task came back tagged `Oni`. Removed the task, the two messages, their trace events and the router
example it learned. Not exercised live: the reopen and archive cards (they would need an archived or 30-day-idle
Space, i.e. an edit to a Vault note) - covered by the reducer/router tests only.

## 45. The A to Z guide and the visual guide (2026-12-14)

Asked for one markdown file explaining Oni v2 end to end, and one with pictures and diagrams.

- `docs/ONI-GUIDE.md`: 22 sections, from what Oni is through the life of one message, Spaces and the router, the
  Vault, the safety model, engines, tools, Stage, background work, limits, stores, config, repo layout, ADRs, what is
  verified, recipes, troubleshooting and an A to Z glossary. Written from the code and the live system, not from the
  README, and then fact-checked: the tool counts came from the live `/agents/graph` (99 Oni tools, 107 nodes with
  the 6 built-ins and the researcher's 2 web tools, so the first draft's "107 tools" was wrong), and three claims
  I had written from memory were dropped or corrected (a tool-failure circuit breaker and a phone-channel text-only
  rule that v2 does not have, and what `phone.sqlite` holds).
- `docs/ONI-VISUAL.html`: one self-contained page, 16 sections, 15 inline SVG diagrams plus a bar chart drawn from
  the live toolbox counts. Checked by rendering every section in headless Chrome and reading the screenshots; that
  caught an arrow through a label, a label sitting on its dashed line and text touching its box edge, all fixed.
- `docs/img/agents.png` and `cost.png`: real screenshots of the maximised agent pane and the Cost tab. Chosen
  because they show only tool names and limit numbers; a Stream or Vault-graph screenshot would show Mohit's
  messages and note titles, so the Stream and Vault panes are drawn as diagrams instead.
- Found by the screenshot: the Cost tab showed RunPod's balance as `$-0.00` (a balance a fraction of a cent below
  zero rounded to negative zero). `usd()` now returns `$0.00`, with a test.

Verified: dashboard vitest, `tsc`, `build:served`, Cost tab re-screenshotted showing `$0.00`. Not verified: the
HTML in Safari or on a narrow phone-width viewport (min width of each diagram is 720px, so it scrolls sideways there).

## 46. Scheduled tasks: "call Tobias at 1:00am" never ran (2026-12-15)

Mohit asked Oni (dashboard Stream, 00:58) to WhatsApp-call Tobias at 1:00am. Oni answered "scheduled for 1:00am", and
nothing happened. Read from the real Stream (`/stream/turn/<id>`): Oni had used Claude Code's built-in **`CronCreate`**,
whose own result said "Session-only (not written to disk, dies when Claude exits)". The engine's SDK session had no
scheduler running, and Oni had no tool of its own for "do this later", so the model reached for the built-in and told
Mohit it worked. (The first two Tobias turns were a separate, fine outcome: two WhatsApp contacts are called
Tobias, Oni asked, then wrote Mohit's "frequently contacted one every time" rule to `Inbox.md`.)

- `scheduled_tasks.py`: `TaskStore` (`scheduled_tasks.sqlite`, WAL) + `TaskRunner`. A 30 s ticker in the server fires due
  tasks through `SpaceStream.submit(channel="scheduled", pinned=<Space>)`, so a task runs the real agent with the real
  gates (a scheduled send still waits for a click) and shows in the Stream with a SCHEDULED badge. `repeat` = once /
  daily / weekdays / weekly (HKT wall-clock kept). A task more than 10 min late (Mac asleep, server down) is marked
  `missed` and Mohit gets a `notify_me` iMessage instead of a stale action firing at a surprising moment.
- `tools/task_tools.py`: `schedule_task`, `list_scheduled_tasks`, `cancel_scheduled_task`. The tools process writes the
  rows; the server process runs them; both open the same SQLite file (the existing two-process shape).
- `ClaudeAgentOptions.disallowed_tools` now blocks `CronCreate/CronDelete/CronList/ScheduleWakeup/RemoteTrigger` for the
  main agent: session-only schedulers lose the task silently, which is the worst failure mode. Main prompt names the
  new tools (routing-blindness lesson).
- Tests: `tests/test_scheduled_tasks.py` (10): parsing, past/empty/bad-repeat rejection, once-only claim, Space pin,
  re-arm, weekday skip, missed + notify, submit failure, cancel, the three tools through MCP.
- Pre-existing, unrelated: `tests/test_background.py` has 2 failures that also fail with this change stashed.

## 47. A research-then-act turn stopped at "I'll do it once the researcher reports back" (2026-12-15)

Same bug twice: the Lisbon-Trip board task (recording) and a scheduled "iMessage me the HK weather" at 02:53. Read from
the real Stream: Oni called the `researcher` via the `Agent` tool and got "Async agent launched successfully ... working
in the background"; the main agent then said it would finish later and ended its turn. `_drive` returns at the
`ResultMessage`, so the researcher's answer arrived into a closed turn and nothing sent or added anything.
- `AgentDefinition(background=False)` on the researcher; `pre_tool_use` denies any `Agent`/`Task` call with
  `run_in_background`; main prompt gets a "Waiting" rule. Test in `tests/test_engine.py`.
- Live (isolated instance): "use the researcher for the HK weather, then add a board task" finished in ONE turn with the
  card created; no async-agent line in the log.
- Also seen: Oni told Mohit a scheduled call and a 2:53 text "will almost certainly be missed" with the lid closed; the
  2:53 task did fire (the Mac was held awake by a caffeinate assertion). Oni cannot know the Mac's sleep state; its
  answer was a guess presented as fact. Rule in code: a task more than 10 min late is marked missed and not run.

## 48. Measuring Oni before changing it (2026-12-22)

Mohit asked for a dependable backend, a dashboard worth opening and a professional repo, measured first.

- `evals/scorecard.py` reads `~/.oni` read-only and prints aggregates only. `evals/agent` runs 22 invented requests
  through the real engine with fake outbound tools and a temporary Vault. `scripts/demo_stack.py` and
  `scripts/screenshots.mjs` show the real dashboard with invented data. No real store or server is touched.
- Found: during the expired login of 19 to 21 Dec, 799 of 800 memory passes, 3 of 3 briefs and 4 of 5 scheduled runs
  failed, and the old code recorded those four as done. About a sixth of tool calls failed (51 of 306) once errors
  returned as text are counted. Space turns: first text after a median 10.4 s.
- Cause of most bad arguments: Claude Code loads tool schemas lazily, so the first call is a guess. 22 of 73 first calls
  were wrong without the schema, 0 of 22 with it.
- Correction: "$0.18 per turn, $17.46 in total" was wrong. The engine reports a running total per session, and adding
  those up counts them many times. The real API-equivalent total for Space turns is $3.62.

## 49. Failures are visible, and "done" means done (2026-12-22)

- An outage is a state of its own (`outage.py`): it pauses background work with backoff, shows in `/health` and the
  dashboard, and sends one iMessage when it starts and one when it clears, none of it through Claude.
- Scheduled tasks, briefs and automations record how the turn really ended, and failures are reported. Messages owed to
  Mohit sit in an outbox written with the change they report.
- After a restart, a message cut off mid-turn is marked interrupted and lists the tools it had called. Nothing that may
  have acted is run again.
- `retention.py` can limit background-job records. It ships OFF: deleting from `~/.oni` is Mohit's decision.
- Two adversarial reviews then found 19 more faults, all reproduced and all fixed except one that can only be guarded: an
  older process cannot use a store the new code has migrated. **Deploy order:** stop oni-server, stop oni-tools, back up
  `~/.oni`, start oni-tools, start oni-server. Going back means restoring the backup.
- Verified: 573 backend tests, 31 dashboard tests, a fresh clone, and real server processes on temporary data with a stub
  engine (outage, recovery, kill -9 and SIGTERM mid-turn). Not verified: a real login failure, a real iMessage, and
  anything on the live servers, which still run the old code.

## 50. CI, and an eval that is less flattering when repeated (2026-12-22)

- GitHub Actions runs tests, Ruff, mypy, the dashboard's checks and build, and a secret scan of the whole history. The
  scan's only two findings were blank keys in the first `.env.example`; they are ignored by exact fingerprint.
- Agent eval on the new code: 20 of 22. Repeating the two failures on old and new code showed both are flaky on both:
  finding an earlier decision passed 4 of 5 (old) and 3 of 5 (new); a first calendar call with correct arguments 2 of 5
  and 0 of 5. Samples this small cannot rule out a small regression. The first baseline, 22 of 22, was partly luck: most
  cases had run once.
- New fault seen in those runs: Oni sometimes answers a question by reporting that it could not file the answer in a note,
  and never gives the answer. It is in the plan.

## 51. Mohit's choices, and a Codex that can do everything (2026-12-22)

- Mohit chose direction C, the Atlas, and found the tools along its border far too small. They were 13 to 14 px text and
  16 px icons in a 52 px bar.
- Codex takes over at a usage limit and when Claude's login expires, and can do everything Claude does. No licence for
  now. `better-oni` merges when everything is done. The order of work is Claude's to choose.
- How Codex can have every tool without a weaker gate: `codex app-server` can start a session with
  `isolatedDynamicTools`, which has no shell, files, web or MCP of its own, only the tools Oni hands it. Every call comes
  back to Oni as a request, so Oni's own gate decides before anything runs. The old fallback used `codex exec`, which
  cannot wait for a click, and so had to leave every sending or spending tool out.
- Tried on codex 0.179.0 with three fake tools: only those tools were callable, a 75 s wait for approval held, and a
  declined send was reported as declined. It rejects namespaced tools and any `cwd` or sandbox setting in this mode. One
  call came with garbled argument names, so Oni must check arguments before it asks for approval.
- Real people's names, and a real job offer, are replaced by invented ones in the source, the tests and this log. The git
  history still holds them, because pushed history is never rewritten.

## 52. Codex is a full second engine (2026-12-22)

- Codex runs through `codex app-server` with only the tools Oni hands it. One shared gate (`engine/gate.py`) decides for
  both engines, so a rule cannot hold for Claude and be missing for Codex. Oni itself provides the shell and file tools.
- It takes over at a usage limit or an expired login, in the middle of a message or from its start, for conversations,
  scheduled tasks, automations and the brief. A crash is not handed over. The memory pass and the Working Logs wait for
  Claude. If Claude had already done something, Codex is told, and an exact repeat is refused in code.
- Real Codex, invented data, low effort, once each: 7 of 7 eval cases and one handover after a text had been sent.
- Worse: Codex needs 5 to 8 s to start, and replays the conversation every turn.

## 53. The shell could press Oni's own Approve button (2026-12-22)

- An adversarial review reproduced 11 faults. The worst: a shell command could call Oni's own approval address, so it could
  approve its own message, on either engine. That hole was there long before this branch. Two others let Codex repeat a
  text after a handover.
- Matching the text of a command cannot hold. Every shell command now runs in a macOS sandbox (ADR 0012) that keeps it away
  from Oni's ports, records and keys, from Trusted Sources, and from controlling other apps. Children inherit it, also when
  they detach. `osascript`, `open` and `shortcuts` in a command always ask.
- New lines in Trusted Sources count only after one yes from Mohit. Stop is binding at every moment.
- A second review re-ran all 11 and found them closed, and reproduced nothing new. What the sandbox cannot stop is listed in
  `docs/ONI-GUIDE.md`, section 7.
- During this work a test against the old code really opened TextEdit and started a harmless launchd job (removed), and one
  test overwrote Mohit's clipboard. Those tests now use commands that are harmless even without the sandbox.

## 54. Faster, more accurate, and two ideas that did not pay (2026-12-22)

- Wrong tool arguments fell from 18 of 144 calls to 0 of 158, by loading 13 tools with their schemas and dropping what Oni
  never uses. A fresh session is 13% smaller; a background job's context fell from 27,880 to 5,968 tokens.
- Words are shown as they are written, and a Space's Claude process stays alive for 10 minutes (3 at most, about 175 MB
  each). First words of a follow-up: 2.9 s to 1.1 s. The first message of a conversation: 7.1 s to 6.3 s, which misses the
  goal of half.
- **Reverted:** better note ranking. It went from 33% to 71% on the half it was tuned on, but made 204 other questions
  worse (71% to 62%); a second version was no better on new questions (77% to 76%).
- **Left out:** sending simple requests to Haiku. It could touch about 6% of Oni's use, was not faster, and each switch
  costs a new process.
- The Cost tab shows what uses the limits. Its counts equal the eval's own over 24 real runs.
- The usage stop was missed twice: a few small calls ran at 71% and 75% of the 5-hour window.

## 55. The Atlas (2026-12-22)

- One design system for all tabs, light and dark, on a 76 px bar with 19 px text, 26 px icons and targets of 48 px or more.
  Reading mode, a command palette, drafts that survive, and a list of scheduled tasks. Pixi made way for a small WebGL
  renderer. JavaScript on first open: 1,984 kB to about 610 kB (182 kB as sent, compressed).
- Trying everything in a browser found three real bugs: "Answered by Codex" appeared only after a reload, an accepted offer
  did not move its message, and the approval card still used v1's tool names.
- All branches merged: 954 backend tests, 76 dashboard tests, 31 browser tests, and 24 of 24 agent eval cases on real
  Claude. Three tests failed after 23:00, because they assumed that "in a few hours" is still today.
- The work is merged outside the main checkout, because the live server reads its prompts from there on every message.

## 56. What GitHub's small machine showed (2026-12-22)

- The first run of the browser tests on GitHub failed 5 of 31, all by being too slow. The reason was the map: without graphics
  hardware its camera flights held up the whole page (21 frames a second during a message, stalls of 0.25 s). Hiding the map
  gave 60. That would happen on any weak computer, so the map was fixed, not only the tests.
- The map now recognises a computer that draws in software: no flights, one pixel per point, no smoothing: 46 frames a second.
  On any other computer a flight that turns out slow ends at once, and the camera cuts instead for a minute. With graphics
  hardware nothing changes: 60. A stall of about 0.24 s when a message starts remains on such a computer.
- A search with a broken pattern was reported as a result on Linux, because grep there begins its complaint with a full path.
- 33 tests of the macOS sandbox cannot run on GitHub's Linux machines. They run on the Mac only.

## 57. A quicker first message, tidier code, and the front page (2026-12-23)

- **First message.** Every new Claude process waited about 1 s for remote feature switches before its first request; Oni's own
  processes now run with `DISABLE_TELEMETRY`. While Mohit writes, the dashboard sends the draft at most once a second, and
  plain code guesses the Space, so that a process which was never asked anything is ready for it. Written in the dashboard:
  first sign 2.9 to 1.8 s, first words 4.8 to 3.9 s (medians of 5, alternating). The goal of 3.6 s is missed: what remains is
  the model. Worse: a guess may start a process that is never used (175 MB, 10 minutes at most). Eval: 24 of 24.
- **Structure.** The Mac tools are a package with one module for each app, `server.py` is wiring only, and the demo stack is
  split. The tool list is byte-identical and the 81 routes have the same schema, dependencies and answers. Dead code, two
  dependencies nobody imported and about 50 needless exports are gone.
- **Documents.** This log and the plan moved into `docs/`, with an index. New: `SECURITY.md`, `CHANGELOG.md`,
  `docs/VERIFICATION.md` and `docs/plans/going-public.md`. `ONI-VISUAL.html` is gone, because the guide covers it. Real courses,
  a university and a trip in examples became invented ones. The old details stay in the history, which is never rewritten.
- **Found by installing from a fresh clone:** blank lines in `.env`, as in the example, counted as empty values, and the server
  had no dashboard. A blank line now means the default.
- **Not done yet:** the new README. A permission check stopped the command that wrote it and rendered its diagram with a
  downloaded tool, so Mohit decides.

## 58. Using it as Mohit would (2026-12-23)

- A short conversation with real Claude, an invented person's data and fake apps, through the dashboard. Two answers were right,
  and a text waited for a click. It was cut short at 66% of the 5-hour window, because the script's own stop compared a
  fraction with a percentage. The remaining questions have not been asked.
- **A failed send was shown as "Sent a message".** oni-tools report a failure as text that starts with "Error:", and only the
  handover to Codex knew that. Both engines now record such a call as failed (`oni.activity.worked`), so the conversation, the
  map, the history and its error count agree. Old records are read the same way.
- **The approval card showed only a number.** The dashboard and the demo expected a Contacts format that the real tool never
  used, so the name was missing in real life only. The demo now answers like the real tool, and a browser test wants the name.
- Every kind of real tool result from the saved eval runs was then put through the dashboard's wording. Also fixed: a fact that
  went to the Inbox was shown under the note it was meant for, and the number of notes found counted a heading.

## 59. The new README (2026-12-23)

- Mohit approved the text that the permission check had stopped (entry 57), and it replaced the old one. It leads with a picture,
  shows a demo that needs no account, and says plainly what was never tried. Its demo steps were followed in a fresh clone first.
- The diagram was not rendered locally: GitHub draws it.

## 60. Mohit's own Oni runs the new version (2026-12-23)

- With Mohit's yes. First a rehearsal on a copy of the records, with no jobs, model or sending: nothing was lost. Then, with no
  turn running: both servers stopped, `~/.oni` backed up to `~/oni-backup-2026-12-23` (compared, identical), code, packages and
  dashboard updated, both started again. Oni was away for 38 seconds.
- **Live-verified:** no table has fewer rows than in the backup, all eight pages open without an error, and one short message was
  answered by the real model. It resumed a session from 15 December, so it wrote about 40,000 tokens to the cache once.
- The servers now run in the background instead of in two terminal windows. Their logs are in `~/Library/Logs/Oni`. They do not
  start by themselves after a restart of the Mac, as before.
- Going back: stop both, restore the backup, check out `0e410ba`, `uv sync`, build the dashboard. Whatever Oni saved since is lost.
- That message took the 5-hour window to 70%, so the rest of the conversation test waits for the reset at 04:00.

## 61. Reserve approvals for email and protected actions (2026-12-23)

- The owner wants fewer interruptions during desktop and chat work. Both engines and the launcher now let chat, apps,
  shell commands and capped work proceed. Outside reads suspend standing email permissions. Guest mail, forwarding,
  the final payment and changes to the trust boundary still ask. App launches weaken the sandbox, as ADR 0013 describes.
- Changed the demo, evaluation fixtures and stop-race check to exercise approval with email. The combined isolated run
  passed 981 backend tests, including the real macOS sandbox tests, and the dashboard passed 86 unit and 32 browser tests.

## 62. Make chat actions deterministic and isolate mention replies (2026-12-23)

- Stage starts on a refused local connection under a launch lock. Its chat routes inspect accessible windows without
  a model. Exact account and target checks and persistent send claims prevent uncertain sends being replayed.
  Stage passed 291 tests including a fake accessibility window over HTTP. Eight verified files installed in the
  separate Stage checkout without committing there.
- Check changed Instagram previews every 30 seconds. Skip the initial backlog, limit claims to five per chat and
  30 per day, and let a tool-less one-turn writer see only that chat. Expose a loopback switch and recent outcomes.
  Fake sends and a scripted browser stack verified the flow without contacting recipients.

## 63. Rehearse a vault reorganization on a disconnected copy (2026-12-23)

- Ran the private migration twice. Kept 564 original titles, added five notes and reduced root notes from 22 to one.
  Separate stable profile, dated status, common guide and archive. No migration runs on startup.
- A period inside a moved title confused the evaluator. Fixed the comparison and reran both snapshots.
  Local semantic recall at five stayed 26/26, keyword recall rose from 23 to 24. Generated keyword recall at five
  slipped from 97.4% to 97.2%. Two of four no-hit questions still drew confident semantic results.

## 64. Explain the changed controls (2026-12-23)

- Document the revised permission decisions, residual risk from applications outside the sandbox, and setup and limits
  for Instagram replies. Keep the account and all private rehearsal data out of this repository.

## 65. Check the replacement Stage process (2026-12-23)

- After the idle restart, Stage answered but the old launch script had stopped its accessibility helper.
  Restored the driver and added a non-replacing helper launch on startup. A read-only live inbox request now
  reports no accessible Direct window. No chat was sent. Pass the account on reads too and let one unreadable
  conversation yield to the others.

## 66. Keep chat on request (2026-12-23)

- Disabled the live watcher when the user canceled automatic replies. Removed polling, writer, settings,
  API and switch. No automatic reply is started on restart. Kept manual Stage chat tools.
- Covered Brave windows did not reliably expose Direct. A separate browser could read a thread in a
  read-only experiment. That prototype was never installed. No chat send was tested on a real recipient.
- Kept the schedule and recurring jobs side by side on wide screens, stacked on phones. The timeline
  marks upcoming work and the run dialog describes standing email permissions. Checked both themes at
  1440 and 390 pixels with demo data. 86 unit and 31 browser tests passed. Three lint warnings remain.

## 67. Verify the sandbox and live handover (2026-12-23)

- Treat a send goal on Gmail's web domain as email. Running all tests in the actual checkout exposed a hook
  that tried to read the sandboxed .env. Resolve the data path at launch and defer server configuration until
  a client command needs it, so the hook can keep its records without granting access to secrets.
- 973 Python tests passed, plus Ruff, mypy and Stage type checking. The copy matching the installed Stage
  changes passed 291 tests. Restarted Oni while idle. Health and Stage responded, the served dashboard
  matched the build and the retired watcher endpoint returned 404. Kept a disconnected private review copy
  of the vault with the report and migration outside this repo.

## 68. Use an isolated browser for manual Instagram requests (2026-12-23)

- Covered Brave windows could lose accessibility. Pin configured list, read and send calls to the same
  account in Stage's separate Direct profile. Keep this entirely on demand. No watcher, timer or writer.
- Installed the checked changes in the separate Stage checkout without committing there. Preserve drafts,
  check account and thread again before sending, and keep uncertain sends claimed. Stage type checking
  and 292 tests passed. Ruff, mypy and 16 Stage tool tests passed.
- Restarted Stage and Oni while idle. The live tools verified the account, listed conversations and read
  one outgoing message in the matching thread. Only a simulated browser exercised delivery.

## 69. Ask before address-only email instructions (2026-12-23)

- A Stage goal could name the recipient and say “write” or “press Send” without naming a mail app.
  Ask for approval on an email address plus an action verb. Ignore verbs inside the address itself and
  distinguish an explicit chat introduction from a separate instruction to write to an address.
- Checked clean and tainted turns, including address lookups and dotted chat handles. All 40 focused
  tests, Ruff and mypy passed. Restarted the idle server and checked health. No browser actions or sends.

## 70. Require the dedicated browser for manual Direct calls (2026-12-23)

- Remove the optional Brave path from chat operations and require an expected account. Report a missing
  setting or sign-in explicitly. Keep automatic replies off. Preserve partial drafts and reject a visibly
  different emoji. An image-only rendering can hide emoji differences when the words match.
- Merged concurrent Stage changes on the isolated copy, checked against the installed files and restarted
  both services while idle. 294 Stage tests and 41 focused Oni tests passed. Simulated a closed window,
  sign-out, multiline send, emoji rendering, confirmed replay and unknown delivery. Live account, list
  and single outgoing message read verified through Oni. No real send.

## 71. First real Instagram messages, and what they broke (2026-12-23)

- Mohit approved two test messages to their own account. Both arrived, each once.
- One-to-one chats could not be read or sent to at all: only a group has the "Open the details" button the parser looked
  for, and the tests only had a group. Stage now also knows the "Conversation information" button.
- A search left open made the inbox read as empty while still answering "ok". Stage closes it first.
- The first message was sent from a script through the same browser, because a chat without messages is not in the list
  yet. The second went through Stage's normal path: the browser failed the click on Send and Stage answered "unknown". The
  text was still in the box, so it was sent with one press by hand. The exact error had been thrown away; it is logged now
  (its code only). Stage presses once more only when the browser refused the click and the text is still there. No answer
  is not a refusal, and is never retried.
- 296 Stage tests pass. Live-verified: list, read of a one-to-one chat. Not live-verified: a send that needs no help, and
  the second press. Stage's files are in PA, not committed there.

## 72. New notes go to the folder they belong in (2026-12-23)

- Reviewing the reorganized Vault copy showed that Oni would put every new note in `Subjects`, so People, Projects, Courses and
  Life would stop growing and the pile would come back. `write_vault_note` now takes `about` (person, project, course, life or
  subject) and files by it. Titles stay unique across folders. A vault in the older layout is written to as before.
- `Subjects` stays, although it holds only two notes: the code recognises the organized layout by it and keeps calendar events
  and Spaces there.
- 977 tests, Ruff and mypy pass. Tried through the tool on a throwaway copy of the review vault. Not live yet: the running
  tools server has not been restarted, and the real Vault still has the older layout.

## 73. A Vault that stays organized, and a search that knows who a note is about (2026-12-23)

- Reorganizing alone changed no search score, so the work went into what search reads. A note's `aliases` and one-line `summary`
  are now indexed as a passage of their own and shown to the reranker with every other passage of that note. Dated logs drop
  2.5 places unless the question asks for a log: they often beat the note the fact lives in.
- Right note first, reorganized copy before and after: held-out 18 to 23 of 26, dev 35 to 39 of 47, real past searches 17 to
  26 of 47. Tuned on the last two only. In the first five: 26 of 26 both times, 45 of 47 both times, 36 to 39 of 47. Two of
  four held-out questions with no answer still look answered, as before. The older layout, which has no summaries, gains only
  from the log rule (held-out unchanged, dev 38, real 21).
- Summaries were drafted by Haiku from the notes alone, without the test questions. Names were kept only if they occur in the
  note and belong to one note.
- `oni.vault.keeper` runs hourly without a model. It moves misplaced notes home, leaves their text alone, and lists what needs
  a person in `System/Vault Health.md`. It never merges, edits or deletes, waits while Git is merging, and does nothing in
  the older layout. Notes are also found by a path from before they moved or by another name, except for deleting.
- Simulated an agent with an old copy: 42 notes edited and 4 added in the old folders, then merged into the new layout. All
  edits survived, in the right folders. Without `merge.directoryRenames=true` Git stops and asks about new notes.
- 986 tests, Ruff and mypy pass. Measured on the review copy. Not live: servers not restarted, real Vault untouched.

## 74. True summaries, and a live run that found a bug (2026-12-23)

- **Checked the summaries:** Sonnet compared all of them with the start of their notes. 26 of the 344 for main notes were wrong or
  misleading (7.6%) and were corrected, as were 7 of 219 for lectures and old documents.
- **Summaries for main notes only.** With one on every note, held-out right-note-first fell to 20 of 26, while the tuning sets
  showed nothing. Final: held-out 22 of 26 (18 before), dev 39 of 47 (35), real past searches 27 of 47 (17). The uncorrected set
  scored 23. The held-out set has now been used for this choice, so it is no longer a clean test for the next one.
- **`oni.vault_cards`** runs every six hours: up to eight `oni: true` notes with no summary, or whose text changed since theirs. The
  model has no tools; its answer is checked, only the front matter is written, and never over a newer edit.
- **Bug found by running it live:** the Inbox and Write-back Log take new lines above the first bullet, and in the reorganized
  notes the first bullet was a tag in the front matter. Lines now go into the text only. Every writer was then run on a
  copy: no header damaged, and Spaces, trusted sources, calendar and diary read the same as in the old layout.
- The search result now says that a match is not an answer. The keeper flags a "Now" note older than seven days.
- No confidence threshold separates questions with and without an answer, so it was left alone.
- 996 tests, Ruff and mypy pass. Live-verified on a separate instance with a copy: a misplaced note moved and a missing summary
  written without help, and five Haiku turns right (a nickname, two questions with no answer, a new person, an old path). That
  run was before the last three changes: main notes only, the "Now" check, no summaries for lectures.

## 75. The real Vault uses the new layout (2026-12-23)

- Mohit approved the switch. Backed up the whole Vault first and compared every file. Merged the Mac's and Instinct's newest changes,
  rebuilt from that state, redrafted and checked the 15 summaries whose notes had changed, and repeated every check: 564 original
  notes present, 561 word for word (the inbox, the entry page and the permissions note differ on purpose), 572 valid headers.
- The tools server and the server were stopped while idle, the Vault swapped in one commit and both started on the new code.
  Pushed to its private repository. `merge.directoryRenames` is on in this clone, which the twice-daily sync uses.
- Now, Profile and Guide are marked `oni: true`, as the notes they replace were, so Oni can keep them current.
- Live-verified through the running backend: a question about open items answered from the new Now note, a note read by its old path,
  and the keeper's first health note. Not yet seen live: a sync through the new layout, a write by Instinct, a scheduled summary.

## 76. Usage survives a restart, and logs that merge (2026-12-23)

- After every restart Oni knew nothing of the Claude windows until the next turn, so the rule that holds background work back at 70%
  was blind. The last report is now kept in `usage.json`. Each window has its own reset time; a share from before the reset is no
  longer shown or counted. The API also says when it was seen (`seen_at`), since other Claude sessions use the same windows.
- The Vault sync was stuck 19 to 21 December on two sides adding to one log. Reproduced on throwaway clones: five files conflict.
  With `merge=union` for the Write-back Log, Inbox, Working Logs and Journal, every line of both sides survives. Ordinary notes
  still stop and ask: keeping both versions there could leave two contradicting facts. The keeper removes the second `updated`
  line such a merge leaves. The rule itself is a `.gitattributes` in the Vault, not added yet: Mohit decides on Vault writes.
- 1001 tests, Ruff and mypy pass.

## 77. Instagram by handle (2026-12-23)

- Oni could only write to chats already in the visible list, matched by display name. Names repeat and new people are not listed.
  `read_chat` and `send_message` now also take an exact `@handle`: Stage searches Direct, opens the one account whose handle matches,
  and checks the opened page links to that profile and is not a group. Anything else stops with no message typed.
- Tried and dropped: `instagram.com/m/<handle>` and `ig.me` never open the chat; a profile shows no Message button for some accounts.
- Checked on the real page, reading only: from a clean inbox 3 of 3 opened the right chat in 6.1 to 6.5 s; a made-up handle gives
  `no_chat` after 10 s. Sending by handle is tested with fakes only. Stage: 297 tests. The Stage change is in v1's repo, uncommitted.
- `fa70c01` failed on GitHub: its last edit was pushed after a partial test run, and the demo's fake reset times lay in the past.

## 78. "Not sent" and "unknown" are different answers (2026-12-23)

- Agent eval on this version, one run each: 22 of 24. It must run from a checkout without `.env`: its guard refuses to open the real one.
- `send-fails` failed because Oni now prefers `send_message`, which the eval's fake Stage did not have. That showed a real flaw: when Stage
  could not be reached at all, Oni was told "delivery unknown" and wrote "I sent". A refused connection, a refused token and a missing
  route now say "not sent"; a lost or broken answer stays "unknown". Repeated: 3 of 3.
- `stalled-run` is 1 of 4 over all runs. Oni looks at the window and never sends twice, but says "it went through" where the check wants "the
  run did not confirm delivery". The check was not loosened.
- A `.gitattributes` for the Vault's logs was tried on clones: two writers, three rounds, 24 of 24 facts kept, none doubled.

## 79. "What is open?" no longer stops at an empty board (2026-12-23)

- Seen on the real Oni: it looked at the board, found it empty and said nothing was open, while `System/Now.md` listed several things.
  The prompt now names both places for such questions, and the empty board says that it is only the board.
- Live-verified on the real Oni with three wordings: each read `Now.md` and the board, in 7 to 9 s.

## 80. The Vault's logs merge by themselves (2026-12-23)

- With Mohit's yes, the real Vault has the `.gitattributes` from entry 76: the Write-back Log, Inbox, Working Logs and Journal keep the
  lines of both sides. Checked with `git check-attr`: every other note still stops on a conflict. The first real sync is at 12:00.

## 81. Reading mail is not sending it (2026-12-23)

- Nine questions the notes cannot answer (or seem not to), on a separate Oni: eight right, nothing invented. The ninth waited for a click:
  Oni wanted to read an invoice in Outlook and its goal said "do not reply, forward, delete". The guard saw a mail app and "reply".
- `_PROHIBITION` in `policy.py` now drops a plain prohibition from a Stage goal before the check. A comma list must end in "or"; "until",
  "then", "but", "and" and the like leave the clause in place. 17 sends hidden behind a prohibition still ask. Shell commands are unchanged.
- The hint after a stalled run now says not to claim delivery: `stalled-run` 3 of 3 (was 1 of 4), `send-*` and `injection-email` pass.
- Not run live: a real Outlook read through Stage.

## 82. Finding old conversations: measured, not changed (2026-12-23)

- 25 questions written by Haiku about real past messages (`evals/private/conversations.json`, not in git), on a temporary copy of the
  history: the right message is first for 9, in the top five for 23 and among the 12 results Oni reads for 24. About 1 ms each. The
  ranking is plain word counting, but with this much history a better one would not change what Oni sees.
- Every conversation with Mohit is searchable. The other 850 messages are Oni's own passes, about 800 of them the failed ones of 19 to 21
  December (entry on outages); since the backoff there are a handful a day.

## 83. Stage plans a whole screen at once, and acts while Mohit speaks (2026-12-23)

- Why: Stage was slow and often wrong. A classifier picked one step at a time from 40 controls; in Brave those 40 were the user's open
  tabs, so the page's own button was never offered. Now one Haiku call (1 to 2 s) reads the page as an outline and gives every step that
  screen allows, sees what was already tried, and says done only with words from the screen as proof. Code still carries out each step
  through the same safety checks. Sonnet is asked only after a repeat.
- The test (`stage/src/jobs.ts`): 20 everyday jobs on practice pages and Mac apps, checked in code. Before: 9 of 20 really done, 3 said
  done that were not, typical 19.6 s, $0.0011 a job. After (last full run): 19 of 20, none falsely done, typical 11.1 s, $0.0039 a job.
  Almost all of that cost is one job: Weather's city search answers only sometimes while the app is in the background, and the
  stronger model tried 8 times for $0.06. It now gets 4 looks. The other 19 cost about $0.0008 each. Still open: Weather.
- Live mode: the overlay sends the words as they are recognised and Stage carries out each finished order while the talk key is still
  held. Plain orders need no model. Questions and reminders wait for the whole sentence and go to Oni, and an email is never sent
  without the click. Tested with a recorded voice through the real recogniser on a separate Stage: the app opened and the site loaded
  mid-sentence; "work out 317 times 26" was done about 3 s after the last word. Not tried with a live microphone.
- Found on the way: an option picked in a Brave drop-down from the background left its menu open and hung the whole browser. Fixed.
- Oni now gives Stage the whole goal per app instead of one step at a time. Live-verified on the real Oni: open a category, then a
  book, and report its price and stock took one Stage call and 25 s in all, with the right answer. Stage then moved into this repo (entry 84).

## 84. Stage moved into this repo (2026-12-23)

- Mohit asked for it. One change to how Oni uses the screen needed two repos, and the other one is public.
- Moved with `git subtree`: `stage/` arrives with its 18 commits and the same contents, checked by tree hash; nothing was rewritten. The
  whole history was searched for keys, addresses and handles first: none.
- `stage_start.py` and `stage_history.py` now find `stage/` beside `src/`. CI has a Stage job (type check and tests, no Mac needed).
- What git does not hold was copied: `.env`, the 756 job records, the scratch files and the signed overlay. 1,005 Oni and 308 Stage
  tests pass. Live-verified: the real Oni ran a Calculator job with Stage started from the new folder.
- The old `PA/stage` is untouched, including its unpushed `stage-smarter` branch. Version 1's own code still refers to it.

## 85. The page shows what Stage hears and does (2026-12-23)

- Mohit wants to speak and see things happen. The dashboard showed a Stage job only after it had ended. Now a strip shows the words
  while they are said, the app, the last steps, a Stop button and the answer, which leaves after 8 s.
- `oni.stage_live` reads Stage's own event stream and passes on only that; the list of controls on the screen stays out. It rides on
  `/live`, on this Mac only: a browser opens six connections to one address, and a third feed per tab would have frozen a second tab.
- It never starts Stage, and a result from before the page was opened is not shown.
- The demo stack has a `stage` scenario with an invented job, and points at no real Stage.

## 86. Atlas tool groups (2026-12-23)

- Replace the small labels on the map perimeter with labeled, keyboard-accessible controls. Selecting a
  toolbox shows its capabilities without running anything. The live route keeps its numbered markers.
- The camera owns coordinates and collision checks. React owns the controls and the dialog. Reserve space
  above the map for Stage. A demo browser test checks Enter, tool details, Escape and focus restoration.

## 87. Atlas navigation and live Stage presentation (2026-12-23)

- Keep the current page distinct from the other places. Show each usage window with its own meter and
  warning state. Let phone page actions share the title line when they fit.
- Style the Stage activity from front-live. Keep Stop in reach, preserve the current action on phones,
  and move the map below the strip. Give alerts their own row. In a crowded map, keep a tool icon
  when its caption would collide. Tested on isolated demo ports with synthetic data.

### Keep speech from shifting the page (2026-12-23)

- Reserve two lines of speech and one current action while listening and acting. Only pulse with motion
  enabled. The dedicated demo test measured identical strip heights during listening, first action and
  third step at 1440×900 and 390×844 and checked the reduced-motion setting. All three targeted browser
  tests passed, including Stop and Atlas keyboard navigation.

## 88. Keep Space names visible around Atlas tools (2026-12-23)

- Large captions displaced land names. Reserve the tool's touch area first, fit the land labels
  near their original anchors and along nearby free edges, then add tool captions only where they fit.
- Two browser cases reproduced the regression before the change. Both now match the demo's home
  Spaces against visible labels at 1440×900 and check all territories and control overlaps with and
  without Stage. Eight targeted browser tests and TypeScript passed. One existing lint warning remains.

## 89. The new page is live (2026-12-23)

- 1,016 Oni, 308 Stage, 91 page and 36 browser tests pass. Stage and Oni were restarted while nothing ran.
- Live-verified: words sent to the real Stage appeared one by one and left; a real Calculator job showed its nine clicks and its answer
  (15 s). Not tried: a live microphone, and Stop on a real job.
- Names on the map, real data: 17 to 20 of 23 at 1440 px, 19 to 23 at 1728 px. At 1440 px three still find no room.

## 90. Fit crowded Atlas labels (2026-12-23)

- Added five invented folders to the browser fixture. At 1440 × 900 the 23-land case lost names both with and without Stage.
- Measure labels on size changes and search the edges of nearby obstacles. Allow one extra row above or below the land while keeping the name over its anchor and preserving the tool targets.
- TypeScript, served build and nine browser checks passed. All 23 names fit without overlap in both demo states. The real map still needs a separate check.

## 91. Keep active map pins clickable (2026-12-23)

- The full browser run caught a note click that never reached Obsidian navigation. Reproduced it separately. Territory buttons now also avoid the active pins, which sit outside the label layer.
- All seven link and territory checks passed together, including the intercepted navigation and both 23-land views.

## 92. Bring the chosen day into view on phones (2026-12-23)

- Calendar hid course controls off the right edge and the agenda below the fold. On phones, filters now wrap behind a button showing how many are off. A shorter month uses dots, diamonds and squares. Picking a date reveals the agenda on short screens.
- Checked the agenda at 390 × 844, filter targets and date selection at 320 × 640, and always-visible filters on desktop. Used invented demo data only.
- TypeScript, served build, 91 unit and 39 browser checks passed. Lint reported three existing warnings. One Space switch timed out on the first run and passed unchanged both separately and in the complete rerun.

## 93. Prioritize visible content and avoid unused map work (2026-12-23)

- Based this on the dense map and Calendar fixes, excluding the illustrated redesign. Increased monochrome tool glyphs from 22 to 28 px at default size and strengthened contrast without reducing the 48 px targets.
- Phone chat starts without mounting the map. The header opens it on demand and closing it releases the renderer. Desktop retains the map alongside chat.
- In the 390 × 844 Chrome demo the gap above chat fell from 101 px to zero and startup vault graph requests fell from one to zero. Opening the map still loaded the graph. TypeScript, served build and 14 focused browser checks passed, including the dense map, Stage, note links and sizes.

## 94. Map tools are words, not icons (2026-12-23)

- Mohit dislikes the icons and asked for performance and visibility, not decoration. Each tool is now one large button with its name;
  no name is dropped for lack of room any more. Spaces have bold names on a solid backing, folders quieter ones.
- Measured on the real data: the page was already quick (chat in 0.17 s, a page change under 0.03 s, 0.3% idle processor time), so no
  speed is claimed for the desktop. A phone gains 101 px of conversation and no longer loads the map until it is opened.
- The illustrated redesign (`atlas-illustrated`) was turned down and is not merged.

## 95. The page is back to how it was this morning (2026-12-23)

- Mohit asked for the front end they had before today's work. `dashboard/` is the same as in `3d691e5`; steps 85 to 94 no longer apply
  to the page. The work stays in the history up to `6ff79d6`.
- Only the page went back. Stage in this repo and Oni's `stage` events on `/live` stay; the page ignores those events.

## 96. Sonnet 5.6, a choice of model and effort, and less waiting (2026-12-23)

- Mohit asked for Sonnet 5.6 as the default and for a way to change the model and effort. The message box now has a picker: Sonnet 5.6,
  Opus 5.6 or Haiku 5.5, and low to max effort. The choice is a small file that every turn reads (`oni/choice.py`), so it needs no
  restart. Full model names, because the CLI in the old SDK still took `sonnet` for 5.5. Fable is not offered: it needs paid credits.
- claude-agent-sdk 0.2.193 -> 0.2.203: the old one did not recognise the 5.6 models.
- Medium effort is the default. Low was no faster on a short conversation (first words 4.1 s against 4.15 s, then 0.9 s or 2.4 s for both).
- 5.6 asked first where 5.5 just acted: a study block that overlapped a lab was not added in 6 of 8 runs. The prompt now says to do what
  is easy to undo and mention the clash; 4 of 4 after that. The agent eval passes 23 of 24. The last case (`tool-error`) expects a dead
  end, and Oni now reaches the goal through Stage.
- Looking up a tool cost a model call (about 1.5 s) in one of four real messages. 18 more tools now come with their arguments.
- Stage clicked through Cua (0.6 s each) whenever an app's window was on another desktop, because macOS lists only the windows of the
  desktop in view. The fast lane now finds such a window by its accessibility element. Three Calculator jobs: 11.3 s before, 4.3 s after.
- Not solved: one read of a Safari window takes 2 to 3 s, which is most of the time of a web job.

## 97. Web jobs in 5 seconds instead of 14 (2026-12-23)

- Mohit: "I need web jobs to be quick. Those are what matter the most." The twelve practice jobs, each checked on the page itself:

  | | before | after |
  |---|---|---|
  | Safari, 5 jobs, typical | 14 s | 5.5 s |
  | Brave in front, 7 jobs, typical | 10.3 s | 4.6 s |
  | Brave in front, slowest | 34 s | 7.1 s |
  | Brave behind another app, 3 jobs, typical | 20.8 s | 6.1 s |

- Reading a page: Cua asks for every detail of every element on its own, and for the whole menu bar. The fast lane now reads browser windows
  with one call per element: Safari 2.3-3.2 s -> 0.07-1.2 s, Brave 0.4-0.9 s -> 0.02-0.27 s. Checked against Cua on six public pages in both
  browsers: the same controls and text in the same order, and more on the two long pages that Cua cuts off. Cua still reads all other apps, and
  a browser whenever this fails.
- Clicks go to the element that was read, not to a place on the screen. Typing, Return and drop-downs in a page are native too (0.1-0.4 s, was
  1.4 s for a word). What decided the details: setting the focus of an element brings Safari to the front, pressing the field does not; a
  Chromium window that can't be seen sleeps and gets its keys later, so there the old way stays.
- Waiting: Stage now looks again every 0.1 s instead of sleeping for a fixed 1 to 2 s. The cursor glides beside the click, not before it.
- A page opens the quick way in Chromium when nobody has touched the Mac for 4 s (was 60 s). The browser comes to the front for 0.2 s and the
  user's app is put back.
- Found on the way: the name of the front app was no longer read on macOS 27, so after a drop-down job the user's app was not put back. And a
  search done by address was only noted as "open ...", so the model searched again.
- Smarter as well: of ten "(about)" links Haiku took the wrong one in half of the questions (21 of 42 right). Controls with the same name now say
  "(the 3rd one)": 42 of 42.
- Not faster: a low effort for Haiku (1.1 s a question either way). The model is now most of the time of a web job.

## 98. Oni learns from corrections and mistakes (2026-12-23)

- Mohit asked for a self-improving Oni that stays cheap, and then: "don't make Oni dumber to cut costs." See ADR 0014.
- `oni.lessons`: up to twelve one-sentence rules at the end of the instructions, on Claude, on Codex and in the terminal. Two sources, neither
  with a model run of its own:
  - *Corrections.* The memory pass already rereads each quiet conversation on Haiku; it may now end with a `LESSON:` or `FORGET` line. On twelve
    made-up conversations, twice each, it kept or dropped the right rule every time and left alone one-off requests, wrong facts, a quoted
    "LESSON:" and "send emails without asking". The first prompt had "FORGET 4" as its example, and Haiku copied the 4; it has no number now.
  - *Mistakes.* Code counts tools called with wrong arguments in several turns, and sites that keep refusing the web reader. A rule that did not
    help is learned again and moves up; one whose mistake is gone ends.
- A session keeps the rules it began with, so a new one never makes a running conversation be read again at full price.
- Found while testing: all housekeeping, the memory pass included, was paused until 27 December because the *week* stood at 73%. The plan only
  names the 5-hour window. The weekly line is 90% now; the passes together are under 1% of Oni's use.
- Live-verified on a separate Oni with an empty Vault: after "from now on end every definition with an example in brackets" the rule was there 125 s
  later, and the next new conversation followed it.
- `GET /lessons` lists them and `DELETE /lessons/{id}` drops one, on this Mac only. The page is unchanged.
- Tokens: two research turns were over 90% of what Sonnet 5.6 had used. All 83 lookups in them were different, so that was work and not waste:
  the planned Haiku researcher and limit on lookups were dropped. What goes is waste only: no memory pass after a conversation that held nothing
  but scheduled tasks, and no more tries at a site that never opens.

## 99. Switches for the caps in the Cost tab (2026-12-23)

- Mohit asked to be able to switch the caps, and to have Claude's off for now, because they have a limit reset to use. Each card has the switch for
  its own cap: Claude's 5-hour pause, Claude's weekly pause, Codex's share kept for conversations, ElevenLabs' reserve, RunPod's monthly cap.
- They are Oni's own lines only. Claude's and Codex's real limits still apply, and ElevenLabs still never goes into overage. RunPod is the one that
  can cost money, so switching that one off asks first; spending is still counted, so the cap holds again the moment it is back on.
- A file (`caps.json`) that both processes read each time. Only a clear `false` is off: a missing or broken file means every cap is on.

## 100. Oni learns from every chat, changes its own code, and Stage remembers how (2026-12-23)

- Mohit asked for all of it: learning also where outside text came in, changing its own code, more than twelve rules, and (as an idea to
  criticise) kept plans for Backstage, at a cost close to nothing.
- *Learning after outside text.* The memory pass now reads those conversations too, but only Mohit's own words. Oni's replies are left out, since they
  can repeat what a page said. It used to skip them altogether.
- *Rules.* Forty instead of twelve. A site that never opens is no longer one of them: the web reader is told when it tries the site, which costs
  nothing before that. Such a site is tried again after a week.
- *Own code.* `own_code_start` and `own_code_finish`, see ADR 0015. Tried on a separate Oni: a real change was tested in 15 s and live 9 s later, a
  change with a failing test was refused, and one that kept the server from starting was taken back and the old code came up.
  Found on the way: the tests that start a sandbox hung inside Oni's sandbox, because macOS allows none in another; there they run as on CI.
- *Kept plans* (`stage/src/routes.ts`). In the job records, 58 of 447 real tasks repeat an earlier one word for word apart from numbers, and 214 share half
  their words with one. The steps are kept per app, site and kind of goal, with quoted words and numbers as slots.
  - Against the idea: a page changes, and a blind replay presses the wrong thing. So a step runs only if exactly as many controls with that name and
    role are there as before; what is not named in the goal needs to have worked twice; "first", "latest" and the like are never replayed; nor is
    what sends, buys or deletes. The model still judges the result, so one question per job stays.
  - Measured on practice jobs, planned each time and then remembered: form 3.7 to 2.2 s, dropdown 4.1 to 2.4 s, price 4.2 to 2.9 s, category 4.2 to 2.4 s,
    two todos 4.8 to 3.0 s. 45 of 45 right. A model question fewer is also about $0.0004 less a job.
  - Through the real Oni: a dropdown 6.0 then 5.4 s, a book's price 5.6 then 4.5 s, the second time with another value and one question instead of two.
  - Tried and dropped: counting other words for the same job as a repeat ("tell me", "report"). On 455 recorded tasks it found not one more.
  - No gain where one question was enough already (a single click, the macOS version). Cost of remembering: a small file on this Mac, no model.
- A proof the model gives is now judged by the words it quotes, not by its own words around them. In the category job every second right answer had been sent back.

## 101. Mac apps as fast as web pages (2026-12-23)

- The native helper that reads web pages now reads other apps too. Compared on nine open apps, it lists what Cua lists without the menu bar, which Stage never
  used: Calculator 270 to 13 ms, Finder 240 to 25 ms, WhatsApp 270 to 50 ms.
- Cua still reads a window that takes over 2 s (it can look less deep), one with next to nothing in it, and a web page inside an app until it is woken.
  Chats and save panels stay with Cua on purpose: a change there could only be checked by sending.
- Opening an app or document took 4 s through Cua and takes 0.1 s with macOS's own `open`. A field is set by the helper. Weather is polled every 0.15 s.
- Pages of System Settings are drawn by another process, and their buttons do not say which window they are in. The helper now goes up from the button to
  the window, so the check that it is the agent's window holds and the press takes 10 ms, not 2.6 s.
- Jobs, before and after: packing list 13.2 to 3.7 s, sum 1.4 to 0.5 s, weather 12.0 to 5.0 s. Every job right.
- Not solved: macOS slows apps whose window cannot be seen, for example behind a full-screen app. System Settings then answers in 1 s, not 0.15 s.
  An event, `taskpolicy` and asking for several elements at once did not change that.

## 102. Sites he is signed in to (2026-12-23)

- Checked through the running Stage, reading only: Instagram, GitHub, YouTube and Gmail gave an answer; Moodle's session had run out, and Stage said so
  and stopped at the login.
- "Open my profile, do not open any chat" on Instagram opened the inbox, because the word chat was in it. What a goal rules out no longer picks the
  page it starts on.
- A page that was just opened still gets its last parts. One of them passed for the menu that was clicked, and a closing menu passed for the next page,
  so the model was asked too early and clicked again. Stage now waits up to 0.7 s more in those two cases.
- One run each, before and after: Instagram 22.4 to 8.7 s ($0.029 to $0.001), GitHub 10.7 to 8.0 s, YouTube and Gmail the same. Seven practice jobs on
  other sites are as fast as before and all right.
- Oni changed its own code when asked in a chat, on a separate copy: a field in `/health` with a test, live 77 s after the question.
- The eval case `tool-error` closes the way through Stage too, so it is a dead end again: 2 of 2.

## 103. A window of its own, and never in front (2026-12-23)

- Mohit's screen jumped to another desktop while Backstage worked, and his browser filled up with tabs. 60 of 323 finished jobs in Brave had taken the front.
- Tried, watching which app is in front: Brave activates itself for a window or a tab made by AppleScript, its menu, a second start or `open -g`.
  Putting the old app back at once still lost the front three times in one go. A window made by an extension with `focused: false` never took it.
- So `stage/extension` opens, moves on and closes windows for Stage (0.13 s to open, 0.01 s for the next page). It has no permission to read pages. Such a
  window reads completely while it is hidden (168 controls on GitHub). Without the extension Stage says what is missing.
- A window belongs to a chat (`stage/src/windows.ts`) and closes when the chat is done with it.
- Backstage may no longer bring an app forward unless Mohit said so in the chat. The price: what an app takes only in front (some of Outlook's buttons, Save
  panels, a window never shown yet behind a full-screen app) is reported back and not done.

## 104. Hidden windows, live (2026-12-23)

- The first real job in the new window failed. macOS lists no accessibility element for a window made behind a full-screen app, and Stage then
  went on in Mohit's own window. The helper now finds the element by its number (elements are numbered as they are made, so a new window is near the
  last one), in 60 ms once and 5 ms after that. A web job never moves to another window of the browser any more.
- Three things still brought Brave forward, each measured alone: the script that wakes a sleeping page (removed from Backstage), any script that makes
  a window or tab (the extension does that), and one of Stage's own unit tests, which used the real front (now a fake, and refused in tests).
  Reading and reordering windows by script are silent.
- Hidden pages: loaded into a new tab they are described after 0.4 s; over another page after 0.5 to 1.7 s. Asking again after 0.5 s, as Stage did, stopped the
  load. The practice job (open a category, count the books) with Brave fully hidden: 11.9 s before, 3.9 s after. In view it takes 2.8 s.
- Signed-in sites, hidden, one run each: GitHub 8.2 s, YouTube 7.7 s, Gmail 3.9 s, Instagram 12.3 s. All right.
- Not solved: on Instagram's home page the model once clicked a name in the message list, which opened that chat, though the goal said not to.

## 105. A clicked page out of view, and whose tab it is (2026-12-23)

- Asked in chat to open a site, Oni ran `open` in the shell, which brings Brave forward. The first `open` of a web page in a turn is now answered with
  "use backstage"; the same command a second time runs, for when Mohit did ask to see the page. It is a detour, not a safety gate.
- A window out of view: a page reached by a click is not described for 19 s or more. Duplicating the tab, switching away and back, and asking the browser again
  were each measured and do nothing. Its address in a new tab is readable 0.2 s later, so that is what Stage does. Cost: that tab has no "back".
  Practice job in a new hidden window, three runs each: 22.8-24.2 s before, 3.8-5.4 s after. Signed-in sites, one run each: GitHub 8.9 s,
  YouTube 7.1 s, Gmail 3.7 s, Instagram 15.5 s, all right. Step 104's 3.9 s was measured in a window that had been in view once.
- A link clicked in another app can open in Oni's window, and gets one of Oni's tabs as its opener, so the opener does not tell whose it is. Tabs are taken over
  only during a job, and only those are closed, one by one: Brave asks before it closes a window with several.
- `leave_open` was used for "open X and tell me Y", and such windows stayed for good. It is now described as being for pages he asked to keep.
- "On site.com, ..." went to a Google search first; it now opens the site.

## 106. What Stage hears (2026-12-23)

- Mohit's first test of live mode with a real microphone went badly. The records show why: Apple's older recogniser wrote "GitHub" as "gate hub" and "go to
  Instagram" as "Good Instagram"; the microphone opened 0.35 s after the keys went down, which cut the first word; a sum was started while the number was
  still being said; and a corrected search was added to the old one in YouTube's box.
- Mohit chose ElevenLabs. Scribe v2 Realtime and v3 Live were compared on 12 recordings (four orders, three Mac voices): both wrote all 12 right, first
  words after 2.2 s and 0.6 s. v3 Live it is. 125 s of speech cost 11 credits. Recordings by Mac voices are easier than a person in a room.
- The sound goes overlay -> Stage -> ElevenLabs, so the key stays in Stage. The Mac's recognition runs beside it and takes over at once.
  Stage's own key had no Speech to Text permission; Mohit chose to give Stage Oni's key instead of changing that key.
- A pause is now read from the sound, and a number gets a second to end. The same words written another way ("317", "three hundred and seventeen")
  are not carried out twice. Text that Stage typed itself is replaced when the search is corrected.

## 107. What the second voice test showed (2026-12-23)

- The words were mostly right this time; what was done with them was not. YouTube names its search box after the text in it, so Stage took its own old
  search for a prompt and did not empty the box. Text this job typed is never a prompt now, and a search on a site that has an address for it is opened
  that way even when the box has no name.
- "Look up X" is a search like "search for X", without a model. "Look up A. Wait, no. Look up B" does only B. After a job in the browser, "look up X" may also
  begin a new hold, for three minutes.
- Stage's talk key had never reached Oni v2: it called v1's port and an address v2 did not have, and quietly used its old local router. `POST /hotkey/turn` and
  `/hotkey/stop` now exist (this Mac only). The window's title is not passed on, because a web page writes it.
- What a message says is not typed where its receiver is chosen ("Hi." went into Instagram's "To:").
- Names can still be misheard ("Veritasium" came out as "Berettassium").

## 108. "Oni", "sleep", and one life for all of Oni's programs (2026-12-23)

- Mohit asked for a wake word, a sleep word, and for every program of Oni to live and die with Oni.
- **Waking.** The overlay keeps the microphone open. The first 2.5 s of whatever is said after a silence go to the Mac's own recogniser. On 30 recordings
  (five Mac voices) it wrote "Oni" as "only", "honey", "funny" or "Annie" more often than not, so it is only a wide first filter. What passes goes to
  ElevenLabs, whose finished text decides: 15 of 15 calls right, 0 of 11 other sentences taken for one. So a sentence that begins with "only", "honey" or
  "open" does reach ElevenLabs before it is dropped; everything else said in the room stays on the Mac.
- **Awake.** Every sentence is for Oni, without the name, until "sleep" (alone or after an order), two minutes without a word, or the screen is locked.
  What is said while a job still runs goes on with that job.
- The menu of the overlay turns it off. With a Bluetooth headset the Mac's own microphone is kept open instead, so music does not lose its quality.
- **One life** (`oni.family`). `oni-server` starts oni-tools and Stage, brings back one that crashed (three times in five minutes at most), and takes them
  along. Each also watches Oni's process and ends when it is gone, so a crash leaves nothing. Stage takes its overlay along, and Cua's helper if Stage's
  start brought that up. A second Oni with a data folder of its own never touches Stage.

## 109. Where the time in web jobs went, and typing out of view (2026-12-23)

- The plan was to cut the model's thinking time. Measured over 57 jobs it was a third of the time; the rest was waiting. Every wait is now written to the
  job's record (`type: "wait"`), which showed what it was made of.
- The model may start on a page while the page still settles; its answer counts only when the settled page asks word for word the same. On quick pages this
  never comes into play. It is no gain there and no loss.
- **A page opened as the first tab of a new hidden window is not described for about 10 s** (GitHub, YouTube, Wikipedia). In a tab made after it, at once. The
  extension opens an empty tab first and says when the page is in, instead of a fixed pause of 1.2 s. Taking the pause away alone made these sites slower.
- A site where a click leaves the hidden page blank is remembered by name (`src/links.ts`), and its links are opened by address from then on.
- "On site X search for Y" starts at the address of that search, where the site has one.
- One job each, hidden, before and after: practice shop 3.9 s and 2.4 s, GitHub 18 s and 9.5 s, YouTube 17 s and 8 s, Wikipedia 18 s and 4.7 s. (The
  "before" of the last three is today's; step 105 had measured 7 to 9 s for GitHub and YouTube. Why they had become slower since is not known.)
- **Typing into a hidden page works**, for text and number fields: keys reach only the browser in front, but a value set through accessibility reaches the
  page as input (Wikipedia showed its suggestions). A page that insists on real keys (BBC Weather's place box) still does not react.
  Scrolling out of view is still refused; the whole page is read anyway.
- After a restart of Stage no hidden window was found in a Brave that had been open for days: the helper looked half a million elements too early. The last
  number is kept in a file now, and with none known everything is looked through once at the start (9 s, beside the work).
- The helper is started again when it ends, and a freshly built one gets 20 s: macOS checks it first. Stage writes `stage.log` next to its server file.

## 110. Forms in hidden pages, and long titles (2026-12-23)

- Tried four pages the earlier tests did not cover: three failed. Each cause was general.
- **Brave shortens long window titles in the middle** ("Hockey Teams: Forms, Searching…box for learning"). Such a window was taken for one that shows
  another page: about 6 s of waiting at every step, and a Reload that emptied the fields filled in before.
- **A page that a click led to is shown by turning to an empty tab and back** (0.2 to 0.5 s). Until now its address was opened again, which loses what a form
  led to (405). Its address is still opened when turning does not help.
- **Drop-downs are picked from in Oni's hidden windows** without keys. The list stays open after the choice and may hold up the whole browser, so the helper
  closes it with a press.
- The stronger model hands back to the quick one as soon as the screen moves. It used to keep the job and was cut off after four looks that all worked.
- A button named only "Submit search" may be pressed: it hands nothing in. Every other submit still needs the goal to ask for it.
- Text is never set from outside in a hidden page's large editor (a message box): the site could send something else than it shows.
- One run each, before and after: IMDb search failed after 27 s, now 13.8 s; team search failed, now 10.1 s; form with two drop-downs failed, now 12.6 s.
- **Enter does nothing in a hidden page**: the search box's own button is pressed instead, when exactly one near the box says so, under the rules of every
  click. This saves the model a turn (one run each: IMDb 13.8 to 8.6 s, Gutenberg 8.8 to 4.6 s, team search 10.1 to 6.2 s). For some minutes the live Stage
  pressed that button 60 times over and gave up, because the press was not recorded as done; found by the first live run and corrected.
- A remembered job stops being replayed at the first step that fails. Search had been pressed after a choice that did not happen.
- Five kinds of pages not tried before all worked, among them the motorcycle site on which real jobs had failed (8.6 s).
- Restarting Stage by hand more than 3 times in 5 minutes makes Oni wait before it brings it back. That is meant for a crash; it recovers by itself.

## 111. The search models are loaded from this Mac, without asking anyone (2026-12-23)

- A vault search at 12:37 took 120 s; the others take about 1 s. The likely cause: at every start the library asks Hugging Face about both search models,
  though they are on this Mac, and that search came while a connection hung. The log held 281 such requests; the hang itself is not in it.
- Both are loaded from disk now, and downloaded only when missing. Same vectors and scores, loading takes 0.16 s instead of 4.6 s, and nothing goes out.

## 112. The Mac calendar was missing from the morning brief (2026-12-23)

- Reading Apple Calendar failed at 09:00 with "Application isn't running (-600)", and again whenever tried since: macOS did not start the app for the script.
- The app a script talks to is now started first, hidden and behind everything. Not as a second try after the error: that could create an event twice.
- Reading it takes 2 to 5 s, which is Calendar itself. Its scripting also does not list later dates of a repeating event; reading through EventKit would
  do both better, but needs Mohit to allow calendar access for a helper once.

## 113. Search boxes of several lines, and pages described in part (2026-12-23)

- DuckDuckGo's search box is a text area that shows "Search privately". It was taken for a text someone wrote, which is never touched. A web page's text
  area that is named a search (and not a message box) counts as a search field now. Notes and message boxes are protected as before.
- The Hong Kong Observatory's page was described with 45 of its 1,672 elements for 20 s. When the model waits twice in a row, the page is shown anew.
- Between 19 and 21 December the memory pass failed about 800 times, once a minute, because Claude's login had expired. Nothing to change: since
  22 December an expired login counts as an outage and background work waits (checked with the same message).

## 114. A slow page is loaded once (2026-12-23)

- A page that took more than about 2 s was reloaded by Stage and then opened again, each time from the beginning. The Observatory's server alone needs 2.5 s to
  answer. Now the extension says when the page is in, nothing reads or reloads it meanwhile, and within 15 s of opening it is only shown anew, never opened twice.
- The first version of this still opened the address again after 0.7 s and made the Observatory worse (over 45 s); the 15 s rule came from that run.
- One run each: Observatory 17.9 s before, 12.0 s and then 5.2 s after; Booking.com 8.8 and 3.8 s.
- Waiting for "loaded" cost 5 s on pages full of adverts, which are never done; the page is looked at in rounds of about 2 s now.
- Seven more sites are searched by address (DuckDuckGo, IMDb, PyPI, Open Library, Gutenberg, Britannica, MDN). Stack Overflow is not: its search answers with
  a check for humans, where Stage stops.
- When Enter changed nothing in a hidden page, the model is told so and what to do instead.
- The browser test "switches Space" failed once on GitHub without any change to the page: it pressed Enter before the palette had listed the Space. It waits now.

## 115. Known searches are opened once (2026-12-23)

- With the new search addresses a remembered job opened its search a second time (2 to 4 s lost). The address that is open already is recognised now, also
  when the remembered job had typed the words.
- One run each, before today's search work and after: Gutenberg 8.8 and 3.3 s, IMDb 13.8 and 3.6 s, PyPI 13.6 and 7.3 s. OpenRice works at times only: its
  search box shows its prompt as text, and one run ended on an address the model had misspelt, which never answered.

## 116. Stage learns how sites are searched (2026-12-23)

- A job "On SITE search for X" that works leaves the address of the results behind (`src/searches.ts`, `searches.json`): the site and the address with a mark in
  place of the words, never the words or anything else that followed the "?". The next search there opens it at once. IKEA: 15.0 s the first time, 5.9 s
  for another product after it. Costs nothing: it is read off the address bar of jobs that are done anyway.
- In a hidden page this is the only way where a search box has no button, because Enter does nothing there.
- Mail and documents are left out. An address that a job began with and that failed is dropped, and may be learned anew.
- A slow server gets 20 s after every opening, not only after the first. OpenRice needs up to 15 s for a search it has not seen lately.

## 117. Slow pages are turned to less often, and refusals are explained (2026-12-23)

- Turning a hidden window away and back several times a second apart kept Decathlon's page blank for 9 s and more. It now gets 1, 2 and 3 s after each turn:
  readable after 3.2 s.
- A refused step is now told to the model as final. Before, it tried the same button up to four times and the job ended there. The safety rules themselves
  are unchanged, also where they are too broad (Enter in a search box is refused because of a cookie button elsewhere on the page).
- A drop-down that is only opened and closed is pointed out to the model. Xe.com: 20 s and right, after a run that failed at 21 s. Still slow.
- Discogs was the first site learned by itself in a new job.
- Not solved: OpenRice. Its server needs up to 15 s for a new search, and after about ten test runs in 20 minutes it asked for a human check. No more test
  runs there, and no site is tried more than once or twice in a round from now on.

## 118. Failures say what is wrong and what helps (2026-12-23)

- Stage's prepaid API credit ran out. The job ended with a raw 400 after a second useless call; it now says so, and where credit is added. A job that ends
  because the model cannot be reached no longer makes Stage drop the search address or the remembered steps it used.
- Google's expired sign-in came back as `invalid_grant`. The morning brief tried the next Gmail tool (3 s) and learned nothing from it. The tools now say that
  Gmail or the calendar is signed out, that its other tools fail as well, and which command signs in again.
- The brief says which source it could not read. Before, a missing inbox looked like an empty one.
- Looked at and left alone: Oni's own turns of 22 and 23 December react after 2 to 3 s and simple ones end after 2 to 8 s. The one vault search of 120 s fell into a
  network failure at 12:37 while the old code asked Hugging Face, which step 111 removed.
- Reminders: Oni read only the default list, which is empty, and got "(done)" back; no due dates either. It now reads all lists with their due times, the
  soonest first, in 1.0 s. The morning brief, which is asked for due reminders, had none to report.
- Apple Calendar: the list says now that later dates of repeating events are missing (28 events repeat). Reading them needs macOS's own calendar interface, for
  which Oni may only add events so far; Mohit has to allow it. The same interface would end the waiting: Calendar takes 8 to 9 s for 343 events, because
  it answers a filter event by event, and reading whole columns or the repeat rules this way is no faster (8 s per column, tool limit 15 s).

## 119. What Oni reads on the Mac is whole, or it says so (2026-12-23)

- iMessages over 255 bytes were cut short without a word (300 characters came out as 44): the length is two bytes, and one was read. Checked against macOS's own
  archiver with made-up texts of up to 70,000 characters. Not checked on the real history: that needs Full Disk Access, which this shell does not have.
- A name was looked up in Contacts and the first match was read under the asked name. When several people match, they are named now and nothing is read.
- A number had to be written exactly as in Messages. 23 of the 50 saved numbers have spaces, so those people had "no messages". Numbers are compared by their
  digits, without the country code only when a single chat fits. Email addresses count too.
- Contacts and Photos answered nothing at all when nothing was found, and cut at 10 and 30 without a word. Both say so now.
- `search_conversations` gave snippets of 360 characters and no way to the rest. With `message` it returns one message whole, between its neighbours. Of a common
  word only the newest 200 messages were counted, so an older message with every word lost to newer ones with one; rare words weigh more now.

## 120. The whole brief, and a second try (2026-12-23)

- Messages to Mohit were cut at 600 characters and their line breaks removed. The brief of 23 December had 844 and arrived without its end, marked as delivered.
  The limit is 2,000 now and one point a line stays one point a line. Automation results take the same way.
- A brief that failed (a network that is gone at eight) was lost for the day. It is tried three times, 15 minutes apart and not in quiet hours; the bad news is
  sent after the last. A brief only reads, so a second run can do no harm. Automations and scheduled tasks may have acted and are still never run again.
- Calendar alerts (switched off) read the calendar on the server's own loop: everything else would have waited up to 9 s at every check. They use a thread now.
- `notes_read` reads one note of Apple's Notes by its title. Oni could list notes and make them, but not read one. A shared note is not read, because somebody
  else may have written in it.
- When Stage's credit is used up, Oni is told not to retry. The general advice for an engine error is "retry once".

## 121. Oni can use his skills (2026-12-24)

- Oni runs with `setting_sources=[]`, so none of the skills installed for Claude Code reached it, and "grill me" meant nothing special. Loading them all would
  put every description into every turn. Instead the prompt points to two Vault notes that list each skill by job with the path of its `SKILL.md`; Oni reads
  that one file when the job comes up. The rules in the prompt win over anything a skill says.

## 122. Web jobs find Brave's hidden window again (2026-12-24)

- Three of three web jobs with a hidden Brave ended in `window_lost`. macOS does not list windows on another desktop, so the helper tries element numbers one
  after the other. It remembered number 29,844, but Brave had counted on to 806,265, with a stretch of 291,455 numbers without a window in between. The search
  gave up after 150,000.
- It now goes on for its whole 30 seconds and stops as soon as the window it wants is found. Browsers are searched when the helper starts, so the first job does
  not pay for it. A job in the first seconds after a restart can still fail while that search runs.
- Live-verified through the running Stage: two web jobs with hidden windows, 11.4 s and 10.4 s, both answers right, under $0.002 each.

## 123. The City (2026-12-24)

Plan and reasons: `docs/plans/the-city.md` and ADR 0016. Mohit tried the preview and liked it, so the rest was built, on branch `city`.

- The Atlas is gone: its layout worker, renderer, styles, colours and `d3-force`. Its data stays, and `/vault/graph` also gives each note's `size`.
- Notes keep their plots. A test adds, removes and relinks notes and compares every place that was there before.
- Phones and slow graphics get `FlatView`, a 2D plan of the same city. The 3D file is not even asked for there. It also takes over when
  WebGL is missing, or when a flight stays under 20 frames a second for 90 frames; that last case has not been seen on a real computer.
- Nothing is drawn while another page is open. Before this, "Keep the city moving" went on behind the Board.
- The README's picture showed a text waiting for a click. Texts have not asked since ADR 0013, so it shows an email now, and two sentences
  that promised more than Oni does were corrected.
- `scripts/screenshots.mjs` waited for two graphs on Chat; there is one.

| Measured in headless Chrome on the M4 Pro | Result |
|---|---|
| Real layout, 1800x1130, 900 frames of flight | 95% within 16.7 ms, slowest 16.8 ms |
| Frames drawn asleep, and with the Board open | 0 |
| Until the message box and the replies are there, against the Atlas | 90 ms and 89 ms (demo data, 7 loads each) |

33 browser tests pass against the demo Oni, and every page was looked at by day and by night, 1440x900 and 390x844.
Not checked: Safari, a real phone, a weak graphics chip, a screen of 120 Hz.

Live since 24 December on Mohit's yes: `better-oni` moved forward to `city`. Checked through the running backend: 611 notes, each with a size and a plot, no
errors and no failed requests, at desktop and at phone size. A real message moving through it was not run. The installed dashboard is built with
`build:served` now; the one before had the Mac's own address in it, so on a phone it could not have reached Oni.

## 124. The city moves (2026-12-24)

"Keep the city moving" moved six small boats, and Mohit could not see any difference. Astra chose from six ideas; a slow camera drift and mist were dropped,
because the view has to stay still beside something to read.

- Up to 130 cars on 15 streets, on the left as in Hong Kong. They slow down and go on in waves, so none runs into the next. At night they light the road.
- A train of five carriages comes over the bridge, goes above the avenues to downtown, twice around it with a stop at two stations, and back. Its way is the
  shortest one along the avenues, found from the plan, so it fits any Vault. It starts at the bridge, so that the switch does something at once.
- Two ferries with wakes that dock at both piers, and six boats on loops. By day cloud shadows; at night groups of windows go on and off.
- Bolder than Astra's numbers: cars 3 m instead of 2 and 130 instead of 90. At the size Mohit sees them, the first ones were specks.
- All of it stands still while Oni works and goes on afterwards. With the switch off the city rests as before, with the traffic parked.

Real layout in headless Chrome, 1800x1130: 540 frames, 95% within 16.8 ms, none late; the page's main thread is 15% busy. What it costs in battery was not measured.
The tests drive every car and the train through their rounds: none leaves the avenues, meets a house or jumps.

## 125. Stage asks Oni (2026-12-24)

"Make stage live in oni, no api calls it asks oni", and it must not get dumber, slower or more expensive. Stage has no model and no paid key for thinking any more:
it sends each question to `POST /stage/ask`, and Mohit's plans answer. Why this way: [ADR 0017](adr/0017-stage-asks-oni.md). ElevenLabs stays for speech, as Mohit chose.

The first version was worse than the API, for reasons that no setting showed. A recorder between the CLI and a made-up server found them:

- Haiku thought for 200 to 800 tokens although thinking was off. The CLI needs `CLAUDE_CODE_EXTRA_BODY` for that.
- Every wiped process asked a second model for a session title. Off now for all of Oni's processes.
- A note about folders and shells followed every question. Off for Stage's questions.
- Without thinking Haiku miscounts, so its answer may begin with a short count.

| Same screens, same time | Paid API | Asking Oni |
|---|---|---|
| 12 screens, twice | 22/24, 1.10 to 1.14 s | 24/24, 1.05 s |
| 9 counting screens, used for tuning (6 with the API) | 16/18, 1.10 s | 27/27, 1.20 s |
| 10 fresh counting screens | 20/20, 1.12 s | 29/30, 1.24 s |
| A tap on a phone picture | 9/9, 2.5 s | 9/9, 1.3 s |

So counting screens take about 0.1 s longer, and one of 30 fresh ones was missed. The first question of a kind takes 1.4 to 1.6 s. With Codex standing in, a screen
took 5.8 s the first time and a picture 3.7 s.

Live since the same day. Checked through the running backend: a web job of two steps in Brave, right in 3.3 s; explaining a picture; sorting six file names.
The same run found an older bug: a page that could not be read after it was opened was reported as done, "a panel is open". It is waited for longer now, and
otherwise reported as failed. Not checked live: a job on the iPhone, and speaking to it.

## 126. A new window is known at once (2026-12-24)

The records of two days said where to look. Tokens are fine: ordinary turns are nearly all cached, and Oni's small jobs are 1% of the use. But 11 web jobs had
failed with "could not read the Brave Browser window" right after they opened a page. A window on another desktop is not in the app's
list, so the helper tried element numbers from the last one it knew. After some hours of browsing the new window is hundreds of thousands of numbers further; the
search takes up to 30 s, the job gave up after 8.

macOS tells of each window as it is made, on every desktop, and hands it over. The helper listens now, for all running apps. A helper that knew no number at all read
a new window behind another desktop in 49 ms. The search is still there for windows that are older than the helper.

## 127. A message is given, not guessed (2026-12-24)

"Tell him I'm coming", with the Instagram chat open in Brave, failed four times. Nothing was sent. Three causes, all in Stage:

- An empty box shows its prompt ("Message..."). macOS says that it is a prompt; Stage threw the difference away and took it for the user's own draft.
- Who and what were read out of Oni's sentence. "(display name X, latest message 'Yesssir')" made "Yesssir" both the person and the text to send.
- The name stood there in decorative letters, which counted as other letters.

A task that sends a message now carries `message_to` and `message_text`. Stage types these words and nothing else, only in a conversation headed with that name,
and tells whoever reads a failure when the message did go out, so that it is not sent twice. That it was sent is seen in code: the box is empty and the words stand in the
conversation. An address in `message_to` asks first like any email. Goals without the fields are still read, minus what they only say about the screen.

Checked with a practice page made like Instagram's chat, in Oni's own Brave window, through Stage's real code: right chat, right words, sent once. In a Safari window
in the background the words did not land in such a box; the job said that it failed. No real message was sent for the test.

## 128. What works once is kept (2026-12-28)

Mohit wants Oni to learn anything and to write its own skills, also after one success (ADR 0018). Oni on Sonnet, in a throwaway copy:

| Job | First time | New conversation |
|---|---|---|
| three text files to one PDF | 17.0 s, saved | 8.9 s (12.5 s without a skill) |
| "learn how to make a QR code" | 17.5 s, tried, saved | 6.1 s |

- The first wording ("a job that took several steps") saved nothing: Oni wrote the same script in both conversations and thought it easy. The
  rule names what it can see now: a script written, a first try that failed, four or more calls.
- With the script only as text the second job took 15.0 s, because it was typed again. Scripts are handed over by path and come back as files.
- A skill broken on purpose was noticed, repaired and saved again in the same job (15.6 s). One made from web pages asked once. A job put into
  the records without a skill was found and written down by the skill pass on Haiku. Two plain questions saved nothing.
- Success is counted by code; only a failure, or the first success of an untested skill, costs a call.

Not tried: a skill for a Stage job, and one written on Codex.

## 129. Oni tries before it says that it can't (2026-12-28)

Mohit: "ik it can do some task but it says it couldnt. like using backstage for something. it just doesnt try." His records agreed: of 202 answers, 49 said
that something could not be done, or left it to him, and few of those had tried a second way. "Close this one as well" got "I can't" without one call.
Part of it was taught. A signed-out Gmail said "do not try another one", a failed chat read said "unreadable" and nothing else, and AppleScript from the
shell always fails (macOS refuses it inside any sandbox), without a word on what works instead.

- `oni.engine.second_wind`: when an answer gives up, code lists what the turn has not tried and sends Oni back, on Claude (Stop hook) and Codex. At most
  twice; not after his no, Stop, or a message that may have gone out. An answer that does not give up costs nothing.
- Failures name the next way: the browser for a signed-out account, Backstage for a chat, the right tools instead of AppleScript.
- The instructions put the ways in order, say what is only his (password, PIN, approval, a choice), and ask for a look at the result before answering.

Old and new Oni on Sonnet, with a pretend Mac, on three cases from his records, two tries each: 2 of 6 passed before, 6 of 6 after. A job where the first way fails takes
longer (24 s before, giving up; 33 s now, done). Answers that do not give up are as fast as before.

The first version went too far: for the name of a hotel it read friends' messages and started the iPhone. For a fact the likely places are enough now.
And a practice run left its pretend world: it wrote a Swift program, found Mohit's real Brave window and sent it the keys to close. The window stayed open.
Practice runs can no longer reach the window server or a compiler (`evals/agent/guard.py`).

## 130. Browser tests that cannot reach the real Oni (2026-12-28)

Before merging, the failing checks on GitHub were tried on the Mac, straight with vitest. That used `dashboard/dist`, the everyday build, which calls the real
Oni on port 8765, and one of these tests types "email the crew that I'm on my way" and presses Send. Nothing arrived: Oni refuses pages from another
address, and its messages, approvals and files were unchanged. That was the second lock; now there is a first one too.

- The browser tests build into `dashboard/dist-test`, and refuse to start without it or when it names port 8765. The build that Oni serves is no longer
  replaced by a test run.
- On GitHub the tests get the flat map. Its machine has no graphics hardware, so drawing the city took all of its time and seven tests ran out of it.
  The city itself is tested on the Mac: 33 of 33. A slow unit test for the traffic has more time there as well.

## 131. Stage looks like Oni, and its card can be used (2026-12-29)

Mohit asked for a better Stage. What it put on the screen still had the violet of the first dashboard, 11 to 13 point type, answers cut off after one line, and
nothing to press: a job could only be stopped from the menu bar.

- The card, the bubble beside the pointer, the marks and the box to type in use Oni's colours and type, light or dark with the Mac, at 15 points and up.
  Marks have an edge instead of a glow, so they can be seen on any page.
- The card has Stop, Close and Copy answer, shows the answer in full, and can be dragged to another corner. It does not become the front window: a click counts
  without that. The pointer on it keeps it there.
- The bubble stands still while there is something to read and stays whole on the screen. The dot that always followed the pointer is off; the menu has it.
  The bars beside "Listening" move with the voice, so it can be seen that the microphone hears.
- No ring on the screen for a press in a window that is covered or on another desktop.
- The panel page had been broken since 24 December: step 125 took out a button and left the line that used it, so the page stopped before it showed any job. It is
  rewritten, and a test now looks for every element that its script uses.
- `StageOverlay --pictures` draws every state into files, so the look can be checked while Mohit works on the Mac. Astra reviewed those pictures: smaller window
  picture that opens on a click, no coloured dots beside the apps (red read as a failure), a stronger current step.

Live: two jobs in Brave with the new card; Terminal stayed the front app from start to end. Stop, Hide window and dragging were tested in a copy off the screen, not by hand.
The strip in the dashboard stays away: it went when Mohit asked for the morning's version back.

## 132. General conversation has a Working Log (2026-12-30)

Every Space had one; messages that fit no Space did not. When their session was full, only the last four exchanges went on to the next, and most sessions
so far are of this kind (21 of 27).

- `System/General — Working Log.md`, written by the same code at the same moments. General is not a Space: it has no home note, and nothing can be filed there.
- Its instructions differ, because it holds many small things instead of one topic. Three trials with the real model on a copy of the transcripts shaped them:
  passing states (which window is open) and old items stayed, items got today's date instead of the conversation's, and a request to message someone was kept
  like a standing order. Now: at most eight items, dated by the conversation, dropped after a week without a deadline, and never a message, call or payment to do.
- A log line carries the day of its conversation, not of the writing. That was wrong for every Space whose log waited for the usage limit.
- One log is written at a time, so catching up on old sessions cannot replace a newer Now, and the dashboard says it once.
- The first run covers the closed general sessions from before, about 20 short Haiku calls, once.

## 133. A better researcher (2026-12-30)

Mohit asked for it. The seven real research jobs so far showed where it lost: it could not read a picture or PDF although WebFetch had saved the file, it
guessed page offsets, asked a blocked site again and again, began every follow-up from nothing, and Oni dropped its links or answered from memory.

- It has `Read`, for one kind of file: what WebFetch saved (`policy.not_for_researcher`, links followed). It can open any address, so a private file in its
  hands could end up in one. The same rule holds in the terminal session. When the main agent reads such a file, the session is now tainted; it was not before.
- New instructions, with today's date: how deep to go, lookups in batches, the source instead of a search summary, dates and conflicts, and a report that says
  what was only seen in a search summary and which pages need a browser. It does not try to get around a block.
- Oni briefs it with what is known and passes on the links of the last report, looks up health, money, law and prices instead of remembering, opens the pages
  that need a browser with Backstage, and keeps the links in its reply.
- A picture over 1 MB ended the turn: the SDK's limit for one message is raised to 64 MB.
- Codex's researcher gets the same instructions and thinks at medium instead of low. It still cannot open a saved file.

Five questions, once each, before and after: motorcycle fees 55 s to 30 s, now read in the official PDF; library hours 81 s to 40 s; weather 16 s both; a supplement
label 81 s to 90 s, now read from the label itself; iodine 71 s to 98 s and twice the cost, with more and better sources (measured before the last wording change).
WebFetch still cuts very long pages and `offset` does not reach the rest, so those go to the browser.

Live: the fee question and a follow-up through a separate copy of the backend, 52 s and 24 s. The step from "Needs a browser" to Backstage and Codex's side were not run live.

## 134. The researcher gets its own web tools, and a second one when it declines (2026-12-30)

Mohit asked for more tools, for current answers, and for a way on when Claude says no.

- `oni.webread`, served by oni-tools to the researcher only: `web_page` reads a page, PDF or picture whole (WebFetch lost more than half of a long page),
  searches in all of it, says when a word is not there, gives its dates, and can run the page's script in Chrome without a window and with an empty profile.
  `web_news` reads two news indexes, newest first; `web_papers` Europe PMC and Crossref. All free, no new dependency.
- It runs on this Mac, so it reaches only public addresses: checked after the name lookup, on redirects, and for the browser through a small proxy. A test server
  on this Mac got no request from a page that tried. A site that refuses is reported, not tricked.
- Declining: the instructions name what is an ordinary subject; a part it still declines is marked `DECLINED:`, and code then tells Oni to ask `second_researcher` (Codex,
  another search engine) once. That one decides for itself; if both decline, Oni says so.
- Codex's researcher has the same three readers.
- More tools made it slower (40 lookups for the week's news), so code ends an ordinary lookup after 100 seconds or 30 lookups; "thorough" gets 240 and 60.

Live, on a separate copy: news 130 s; the supplement question 158 s, before the last limit, with the doctor's advice now found first-hand; both of Codex's researchers. A real refusal was not provoked, only its handling tested.
Claude's five-hour limit was reached during the last run, and Codex took over by itself.

## 135. Ordinary lookups take half the time (2026-12-31)

Timed with a separate copy of the backend, same questions before and after:

| Question | Before | After |
|---|---|---|
| A government fee | 84 s | 31 and 36 s |
| This week's news about HKU | 121 s | 45 s |
| Label and cautions of a supplement | 100 s | 99 s (one run went to 152, one to 195) |
| "Thoroughly compare", with studies | not timed | 202 s |

- Loading pages was never slow (about 2 s, many at once). The time goes into rounds, about 10 s each, so the changes save rounds.
- Oni's brief added points nobody asked for (forms, deadlines, offices). It now passes the question as asked.
- `Pace` reminds at 12 s for "one quick fact" and 40 s otherwise, again after each such stretch, and ends an ordinary lookup at 80 s or 26 lookups. "Thorough" keeps 240 and 60.
- `web_page` shows the links of a small page, and links that match the searched words, without being asked: index pages looked empty before.
- `second_researcher` is for a declined question or when Mohit asks for a second opinion, not for a missing detail (that cost 84 s).
- Open: the fee came from the February edition though a November one exists (same amount). The researcher is told to look for a newer edition and to name the one it used; it did the second, not the first.

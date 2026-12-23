# Spaces S4–S5 handoff (from Claude Code, 2026-12-14)

You are continuing a half-built step. Read this file, then `docs/plans/spaces.md` (the approved plan; its numbered
decisions are binding), then `CLAUDE.md`, before writing any code. The latest STEPS.md entries are 39 and 40.

## Hard rules (Mohit's, non-negotiable)
- Repo: `~/Documents/summer26/oni` (GitHub `Mohit-pjcts/oni`, private). You MAY commit and push this repo after
  each finished step. Never force-push or rewrite history. Commit messages end with
  `Co-Authored-By: Codex <noreply@openai.com>` (or no trailer); never put secrets in commits.
- Never commit `.env`, keys, tokens, `evals/private/`, or personal Vault content. `.env.example` = placeholders only.
- Never print or read secret values. No real paid provider calls in tests.
- `~/Documents/summer26/PA` (v1) is READ-ONLY. Never git add/commit/push there.
- The Vault `~/Documents/OniVault` is Mohit's (separate git repo). Don't write to it in scripts/tests; never commit it.
- Stop only processes you started. Port 8000 is v1's backend and `/Applications/Oni.app` is not ours. The current
  dev backend was started by Claude: oni-server on 8765 (pid 67601), oni-tools on 8770 (pid 67463). You may restart
  those two (`.venv/bin/oni-tools`, `.venv/bin/oni-server`) to test.
- Don't send messages (iMessage/WhatsApp/email) on Mohit's behalf. Don't connect the phone. Gmail/Calendar parked.
- No new safety features in Stage. Loopback-only endpoints exposing tool I/O or personal data use
  `require_local_client` (all `/stream*`, `/spaces*`, `/router*`, `/trusted` already do).
- macOS: no `timeout` binary; BSD sed (`sed -i ''`). Use `.venv/bin/python`, `.venv/bin/pytest`.
- Report only what you actually verified. Tests must pass before each commit.

## What already exists (committed: 787c6bc S0–S1, 637ab98 S2–S3)
Backend modules: `spaces.py` (SpaceRegistry from Vault home-note frontmatter `space`, `space_aliases`,
`space_description`, `space_files`, `space_status`; TrustedSources), `threads.py` (sessions `kind="space"`,
`project_id` = Space id, taint/context columns, `stream()` paging, message `channel/turn_id/reply_to`),
`stream.py` (SpaceStream scheduler: per-Space queue, max 3 concurrent turns, re-file, rollover at +20k tokens,
Working Log, events published as dicts `{type, space, message_id, data, ts}`), `router.py` (learning router),
`working_log.py`, `quick.py` (Haiku one-shot), `stream_routes.py` (API), `policy.py` (taint by source),
`approvals.py` (`taint_only`, `release_taint`), `engine/*` (preamble, carryover, identity-checked cleanup).
`NO_SPACE = "none"`.

## Uncommitted work in progress (S4) — keep it, finish it
Backend (done, 295 tests pass):
- `trace_store.conversation_turn(turn_id)`; `GET /stream/turn/{id}` now returns the Conversation shape
  `{index, user, events, reply}` with Onstage entries attached (`stage_history.attach_onstage`).
- `GET /stream` returns `{messages, queued, running, approvals}`; `approvals` lists EVERY pending approval:
  Space ones carry `space` + `message_id` (the running message), others have `space: null`, `job: <thread title>`.
- `SpaceStream.running()` -> `{space: {message_id, turn_id}}`.
- `POST /stream` accepts `attachments: [paths from POST /uploads]`; only files under the uploads dir reach the
  prompt (`dashboard_routes.attachment_note`); the stored message text excludes them. Tested.
- `threads.stream(since=...)` reads FORWARD (oldest first) for jump-to-date. Tested.
- `/stream/events` SSE now wraps each event as `{"data": <event>, "ts": ...}` because the dashboard's `SseParser`
  keeps only `payload.data`; the first event is `hello` (`{"data": {"type": "hello"}}`).
- `/live` events now include `data.space` (Space id, or null for non-Space threads).

Frontend (written, NOT yet type-checked or tested), under `dashboard/src`:
- `lib/stream.ts`: `streamApi` client, `streamEvents()` SSE generator, `peek`, `shortTool`, `taintSite`, `trustFor`.
- `components/stream/model.ts`: pure reducer (`reduce`, `initialState`, `needsQuote`) for pages + live events.
- `components/stream/useStream.ts`: `useSpaces()` (debounced refresh) and `useStream(filter)` (page, scroll-back
  `older()`, SSE with reconnect + re-read).
- `components/stream/SpaceChip.tsx`: chip + `SpacesContext`, `AUTO` sentinel, `spaceHue`, `spaceLabel`.
- `components/stream/SpaceTabs.tsx`: All + auto-opening Space tabs (running/queued/recent, pin/close persisted in
  localStorage `oni-space-tabs`), `+` picker with archive and "new Space…".
- `components/stream/Transcript.tsx`: Claude Code style `UserLine` (`>` + chip, locked while running),
  `TurnSteps` (live steps or trace loaded via `/stream/turn`, tool lines with `⎿` result, click for full I/O,
  Edit diffs, file open links, Stage run loader, Onstage card, collapsed thinking, inline `InterruptGate`
  approvals, per-turn stop link), `ReplyBlock` (markdown, quotes the message when replies interleave).
- `components/stream/StreamPanel.tsx`: tabs + search bar (text search, jump-to-date with "load later"),
  taint bar ([Untaint], [Always trust X]), suggestion card (Create -> creates Space and re-files the message;
  No -> decline), background-job approvals, composer (textarea Enter=send, chip auto/pinned, attach via
  `uploadFile`, Talk button using `VoiceControls`, Stop, Send).

## Remaining S4 work (do in this order)
1. `App.tsx`: open straight into the three-pane `SplitView` on the chat tab (no landing view; keep the
   `split-backdrop` wallpaper). Panel C = `<StreamPanel voice={voiceControls} onFocus={setFocus} />`, kept mounted
   across tab switches (reuse the existing portal `host` trick). Remove `VoiceDock` button (Talk is in the
   composer; still show `voice.error` as a small notice), `ThreadDrawer`, and NavRail's threads/New-chat
   buttons (check `components/nav/NavRail.tsx` props). `useVoice`'s `onThread` callback becomes a no-op.
   The foreign-approvals strip: show only when NOT on the chat tab (panel C shows all approvals now).
   Keep the History tab until S5.
2. A/B dimming: `focus` state in App (null = All). Wrap the bus for VaultPane/AgentPane so they only receive
   `/live` events where `focus === null || e.data.space === focus`; change their `bus` prop type to
   `Pick<LiveBus, "subscribe">`. Show the scope in each pane's header label (e.g. "VAULT · … · MATH2014").
3. `cd dashboard && npx tsc --noEmit -p .` and fix errors; `npx vitest run` (jsdom gaps: no `matchMedia`,
   `AnimationEvent`, `setPointerCapture`; `localStorage` may be a stub — guard). Add vitest tests: reducer
   (`model.ts`: message/running/tool_use/tool_result/reply/refiled/approvals/page merge), `openTabs`, `trustFor`,
   and a render test of StreamPanel with mocked fetch. Existing ChatPanel tests may need updating/removal if
   ChatPanel is no longer mounted (don't delete ChatPanel source until S5).
4. `npm run build:served` (the backend serves the built dashboard at 8765).
5. Live check in a real browser against the running backend (restart oni-tools/oni-server first): tabs open
   themselves, a sent message shows the route chip and live tool lines, the chip re-files a finished message,
   search finds an old message, jump-to-date works, an approval appears inline. Keep test messages trivial and
   clean them up (delete their rows from `~/.oni/threads.sqlite` by id) afterwards.
6. STEPS.md entry 41 (S4: what, why, what was verified), commit, push.

## S5 cutover (after S4 is committed)
- Talk (`/voice/ask`, `voice_ask` in server.py) goes through `stream.submit(..., channel="talk")` and awaits the
  reply; strip the VOICE_HINT suffix from the stored text. `oni chat` CLI and the phone channel also submit to
  the Stream with their channel.
- Remove ThreadDrawer, New chat, the History tab and ChatPanel (and their tests); the Media tab gets a Space filter.
- Delete old non-space threads AFTER confirming the sweep already happened (it did, 2026-12-14; backup at
  `~/.oni/backup/threads-20261214-174238.sqlite`). Also delete Claude's live test sessions (message ids ~127–138,
  `kind='space'`) and the one learned example in `~/.oni/router.sqlite` ("what's 17 times 23?" -> none).
  Ask Mohit before deleting if anything looks different from this description.
- Docs: README, CONTEXT.md terms (Space, Stream, Working Log, Trusted Source), ADR 0011 "Spaces replace threads",
  STEPS.md entry 42. Final live verification, commit, push.

# Plan: one stream, Spaces instead of threads (grilled 2026-12-14)

**Amendment, 2026-12-23.** ADR 0013 replaces the conflicting approval and taint rules below, including
the RunPod exception. Chat, Stage, apps, files, shell and capped work proceed after outside reads.
Taint suspends standing email permissions. Email, forwarding, calendar mail, changes to protections and the
final iPhone payment tap still ask. Programs opened through apps may run outside the shell sandbox.

Status: built. Approved 2026-12-14 (with a self-learning router added). Every numbered decision below was put to Mohit one at a time and
accepted; "default" marks the few I set myself and flagged.

## Goal
Talk to Oni in one place without choosing a thread. Oni still knows everything (the Vault), keeps its working context
small, and files work into the right **Space** (e.g. MATH9100) so notes, logs and generated files stay organised.

## Decisions
1. **One stream.** No threads, no "New chat". One endless visible conversation.
2. **Small context.** Each Space has its own hidden session that **rolls over at ~20k tokens** of context (checked after a
   turn ends, from the SDK's reported usage; default). A fresh session starts at ~3k: read-first profile + Space brief +
   the log's "Now" (<=800 tokens) + last 4 turns. Older context comes back by search (Vault, `search_conversations`).
3. **Oni infers the Space**; a chip by the input box shows it and corrects it. Something new -> Oni asks once
   "make a space for this?", never creates one silently.
4. **A Space is defined in the Vault**: its home note's frontmatter `space:`, `space_aliases:`, `space_description:`, `space_files:`, `space_status:` (prefixed so they never collide with Obsidian's own `aliases:`),
   Notes/logs stay in the Vault; files Oni makes go to `<files>/Oni/`. No new database for Space definitions.
5. **Flat Spaces** (course/project level, no sub-spaces). Seed: one Space for each course and project, using the folder it
   already has; life topics such as a trip -> `~/Documents/Oni Spaces/<name>/` created on first file. Plus **no space**
   for general chat.
6. **One session per Space; parallel across Spaces, queued within a Space.** Replies quote the message they answer
   when turns overlap. At most **3 turns run at once** overall (default; protects rate limits). Stop is per turn.
7. **Tabs**: an **All** tab (default, inferred Space) + **Space tabs that open themselves** when a Space is active
   (running/queued/used in the last hour), pin/close, a `+` picker for every Space. A tab is a **filtered view of the one
   stream**, never a separate conversation. Typing in a Space tab **pins** that Space. Tabs show a spinner and queue count.
8. **Panel C is Claude Code-style**: `>` your message + Space chip; one line per tool call (name, short args, `⎿` one-line
   result, spinner while running; full I/O on click); collapsed thinking; written files with open/reveal and small diffs;
   Backstage/iPhone/Onstage live step progress then the full Stage run; approvals inline; subagent calls indented;
   replies as plain streamed markdown. Replaces the v1 ChatPanel everywhere. **Talk** (realtime voice) lives in the input box.
9. **Old threads**: I (Claude Code) sweep every old conversation first and fold what is worth keeping into the right
   existing Vault notes (no Inbox dumping, a Write-back Log line each, only Mohit's own words from tainted threads),
   back up `threads.sqlite`/`traces.sqlite` to `~/.oni/backup/`, then delete them at cutover. Fresh stream.
10. **Memory pass** keeps writing straight to the Vault (no review).
11. **History tab removed.** Panel C gets search, jump-to-date and infinite scroll-back in the same transcript style.
12. **Channels**: dashboard typing, Talk, `oni chat` and the phone feed the stream with a channel badge. `oni launch`
    (plain Claude Code) and background jobs (brief, alerts, automations, memory pass) do not; a job that needs approval
    shows one inline line in All.
13. **Router**: sticky (follow-ups within ~10 min stay in the last Space) -> local embedding match on name/aliases/
    description (free, ~50 ms) -> Haiku only when unclear -> unsure = no space. Aliases edited in the Vault note.
14. **Chip correction**: queued -> just moves; running -> chip locked, Stop then re-send; finished -> **re-file** without
    re-running (message + reply move, added to the new Space's session, files that turn created move from the old `Oni/`
    to the new `Oni/` by plain code, its Vault log line moves and the Write-back Log notes it).
14b. **The router learns** (Mohit's call, overriding my recommendation): every chip correction and every message sent pinned in a
    Space tab becomes a labelled example (message embedding -> Space). The local step matches against examples as well as
    aliases (nearest neighbours, examples weighted by recency). Learning is visible and reversible: each Space lists its
    learned examples in the dashboard with delete; examples of an archived Space stop counting. Stored in Oni's DB (runtime
    state, like sessions); a correction never edits the Vault note's aliases.
15. **Working log**: one note per Space (`<Space> — Working Log.md`) with **Now** (rewritten, <=800 tokens: in progress,
    open questions, files, next steps) and **Log** (one dated line per session, appended). Durable facts still go to
    canonical notes. Written at rollover, after 2 h idle and on close (Haiku, yields above 70% usage).
16. **Lifecycle**: Oni creates a home note in the right Vault place after you say yes; files folder and log created
    lazily. **Archive** = `status: archived` (out of routing, tabs and the main picker; files/notes stay; still searchable).
    Oni **suggests** archiving, you click. Talking about an archived Space offers "reopen?". No delete feature.
17. **Outputs**: a Space turn's cwd is `<files>/Oni/`; its media (Codex, ElevenLabs, RunPod) goes to `<files>/Oni/media/`
    with the sidecar + `space:`; the Media tab reads OniMedia and every Space's `Oni/media/` with a Space filter.
    No-space turns keep scratch/OniMedia. Board and Calendar stay global; items made in a Space get a Space tag.
18. **Gate and Space folders**: a Space's `Oni/` counts like scratch (write/overwrite allowed even when tainted); deleting
    older Oni files there while tainted asks; anything outside `Oni/` still asks when tainted; sends to people always ask.
19. **Taint by source.** Never taints: Vault, files on the Mac, Board/Calendar/Journal, **all Stage screen reads**, known
    sites (the university's Moodle, `*.uni.example`, plus added domains), messages/email from Contacts and `@uni.example`/`@connect.uni.example`.
    Still taints: web search, unknown sites, unknown senders. The list lives in `Oni — Trusted Sources.md` (Mohit-owned);
    **any Oni edit to it always asks**. Accepted risk: text on screen written by someone else is trusted mid-task.
20. **Taint is per Space session**, lasting until rollover. A `⚠ tainted` line + tab badge, with **[Untaint]** (releases
    anything paused only by taint; sends to people still ask) and **[Always trust this site/sender]** (also adds it to the
    list). Dashboard-only; never a tool, Oni cannot untaint itself.
21. **Layout**: open straight into the three panes (wallpaper behind), Space tabs above panel C only, A/B global but
    dimmed to the Space in a Space tab, input box at the bottom of C (text, attach, Talk, chip, Send/Stop), maximize for focus.
    Replaced by Mohit (2026-12-22): direction C, the Atlas (`docs/plans/better-oni.md`), with a reading mode.
22. **Rate limits** (default): Codex failover applies per Space session, seeded the same bounded way.

## Build order (each step: tests, live check through the real backend, STEPS entry, commit + push of the oni repo)
- **S0 Sweep** (first, read-only on Oni's DBs): back up DBs; read every old chat thread; update canonical Vault notes;
  report to Mohit what changed.
- **S1 Spaces in the Vault**: frontmatter on the 12 seed home notes; `Oni — Trusted Sources.md`; Space registry
  (reads Vault, watches for edits).
- **S2 Engine**: per-Space sessions + rollover + working log; cwd/media routing; session taint + trusted sources +
  untaint endpoint; gate rules for `Oni/`; parallel/queue scheduler (cap 3); `search_conversations`.
- **S3 Router + re-file** (sticky -> local -> Haiku), with a small labelled set from the sweep to check it.
- **S4 API + panel C**: `/stream` SSE (all Spaces), send with optional pinned Space, `/spaces`, archive, re-file, untaint,
  search; Claude Code transcript, tabs, chip, Talk in the input box, search/scroll-back, inline approvals, A/B filtering.
- **S5 Cutover**: Talk, `oni chat`, phone write to the stream; remove thread drawer, New chat, History tab; delete old
  threads; README/CONTEXT (Space, Stream, Working Log, Trusted Source)/ADR 0011 "Spaces replace threads".

## Verification (what "done" means)
- Two Spaces running at once while a third message queues behind one of them; Stop works per turn.
- A session crosses 20k and rolls over; the next turn continues from "Now" with context under ~3k + new turns.
- Router: a correction becomes an example and the same phrasing then routes right; deleting the example undoes it.
- Router: "make it shorter" stays sticky; "the Jacobian question" -> MATH9100; "hi" -> no space; a new topic asks once.
- Re-file a finished turn: files that turn created move, nothing else does.
- Taint: Backstage screen read does not taint; WebFetch of an unknown site taints; Untaint releases a paused write;
  an Oni edit to the Trusted Sources note asks.
- A PDF made in MATH9100 lands in `~/Documents/Courses/MATH9100/Oni/`.
- Real browser: tabs open themselves, the transcript shows live tool lines and a live Backstage run, search finds an old turn.

## Not in scope
Phone UI work (parked), automatic Space creation, sub-spaces, mirroring `oni launch` sessions.

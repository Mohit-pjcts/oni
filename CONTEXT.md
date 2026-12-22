# Oni

Personal AI assistant (Claude API + LangGraph). This file exists to keep this
project's several distinct persistence mechanisms from being conflated —
they sound similar in casual conversation ("memory", "notes", "files") but
are structurally different concepts.

## Language

**Workspace**:
The sandboxed directory (`workspace/`) that `tools.py`'s `read_file`/
`write_file` are confined to — the project's original, most restrictive file
area. Traversal outside it is rejected.
_Avoid_: vault, disk

**Vault**:
`~/Documents/OniVault` — a dedicated Obsidian vault that exists purely as
Oni's own note-store (PLAN.md Phase 27). Distinct from the user's personal
Obsidian vaults (`Courses`, `NovaWorks`) and from this repo's own local
vault — none of those are read or written by Oni. It is Oni's only long-term memory: nothing in
the Vault is ever loaded wholesale into context; it's retrieved on demand
via search, and what Oni learns is written back into it.
_Avoid_: workspace, disk (the whole-Mac surface `disk_tools.py` covers)

**Note**:
A single markdown file inside the Vault. May be authored by Oni (carries an
`oni: true` frontmatter marker) or by the user directly in the Obsidian app.
Notes link to each other via `[[wikilinks]]`; redundancy across notes is
accepted by design, not treated as a defect — the Vault trades curation
for volume and connectivity.
_Avoid_: fact, memory

**Conflict copy**:
A version of a Note that lost a sync race — the phone edited it while the
Mac's copy had also changed. Kept in the Vault's `_conflicts/` folder until
the user resolves it; Oni never searches, links to, or edits what is in that
folder. Nothing is ever discarded automatically.
_Avoid_: duplicate, backup

**Trash**:
The Vault's `_trash/` folder, where a Note deleted from the phone is moved
instead of being removed. Oni never searches, links to, or edits what is in
it, and nothing leaves it except the user restoring a Note or emptying it by
hand. A Note edited elsewhere since the delete is restored, not trashed.
_Avoid_: recycle bin, archive

**Replica**:
The phone app's own copy of the Vault's Notes — the Mac's Vault stays the
source of truth. Holds only the top-level folders the user has switched on,
and only Markdown Notes, never Obsidian's own settings. Edits made offline
reach the Vault at the next sync. Not a second Vault: it has no
independent identity.
_Avoid_: vault (on the phone), mirror, backup

**Stream**

The single timeline of messages and replies from the dashboard, Talk, terminal chat and the Mac phone endpoint.
Space tabs filter it. Background jobs surface pending approvals in All.

**Space**

A flat area of work defined by a Vault home note. Its aliases and description inform routing. Each Space owns
a queue, a hidden session and an output folder under `Oni/`. General conversation uses the `none` destination.

**Working Log**

A Space note whose bounded Now section seeds the next session. The Log section records dated session summaries.
Rollover, idle time and archive trigger updates, subject to the background usage limit.

**Trusted Source**

A source whose contents may enter a session without tainting it. The user maintains site and sender rules in
`Oni — Trusted Sources.md`. Untaint clears session taint and releases actions held solely by it.

**Thread**

An internal transcript record for a Space session or background job. A Space can span many sessions over time.

**Chat**:
A conversation held with the on-device Oni inside the iPhone app (Phase 30).
Stored only on the phone, uses only the five Vault tools, and cannot become a
Thread or move to the Mac. The Mac phone endpoint uses the Stream.
_Avoid_: thread, conversation

**Detached turn**:
A turn started from the iPhone app that the Mac keeps running if the phone's
connection drops (Phase 31). The stream is only an observer; the app finds the
finished answer, or a gate waiting for it, when it reopens. Dashboard turns also continue after disconnect.
_Avoid_: background job, queued turn

## Oni v2 additions

**Engine**:
The model runtime that answers a turn: Claude (Agent SDK, on the subscription), or Codex
(app server, on the ChatGPT subscription) while Claude cannot.
_Avoid_: model, brain (in code)

**Gate**:
The one check every tool call passes, whichever engine asks: allow, refuse, or wait for Mohit's
click. It also taints the session after a call that returned somebody else's text.
_Avoid_: permission check, filter

**Failover**:
Codex answering while Claude is at its usage limit or signed out. Not used when Claude crashes.

**Handover**:
What Claude had already done for a message when Codex took it over: each call with its outcome.

**oni-tools**:
The standalone MCP server (127.0.0.1, streamable HTTP) holding all of Oni's tools. The
Claude engine and the `oni` terminal launcher mount it; for Codex, Oni calls it itself.
_Avoid_: plugin, skills (those are instruction files, not tools)

**Tainted turn**:
A turn in which raw untrusted content (web page, email, message) reached the main
agent. While tainted, outbound or irreversible actions wait for one click. Reading the
Vault never taints.
_Avoid_: unsafe, dirty

**Quarantine reader**:
A tool-less subagent that reads untrusted content and returns only a summary or
structured data, so the main agent never sees the raw text.

**Media Library**:
`~/Documents/OniMedia/` — generated images, audio, video and trained models, each with a
sidecar JSON (prompt, engine, cost, thread). Separate from the Vault, which holds Notes.
_Avoid_: vault, workspace

**Failover**:
Switching a Thread to the other Engine when the current one hits its usage limit. The
Thread's transcript is Oni-owned, so no context is lost.

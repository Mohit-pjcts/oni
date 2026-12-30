# Oni

The words this project uses, and what each one means here. Several things in Oni sound alike in
conversation ("memory", "notes", "files") and are different things in the code.

## Language

**Vault**:
`~/Documents/OniVault` — a dedicated Obsidian vault that exists purely as
Oni's own note-store. Distinct from the user's personal
Obsidian vaults and from this repo's own local
vault — none of those are read or written by Oni. It is Oni's only long-term memory: nothing in
the Vault is ever loaded wholesale into context; it's retrieved on demand
via search, and what Oni learns is written back into it.
_Avoid_: workspace, disk

**Note**:
A single markdown file inside the Vault. May be authored by Oni (carries an
`oni: true` frontmatter marker) or by the user directly in the Obsidian app.
Notes link to each other via `[[wikilinks]]`; redundancy across notes is
accepted by design, not treated as a defect — the Vault trades curation
for volume and connectivity.
_Avoid_: fact, memory

**Keeper**:
The hourly check that keeps the Vault organized without a model: it moves
misplaced Notes to their home folder and lists problems in
`System/Vault Health.md`. It never changes what a Note says.
_Avoid_: cleaner, janitor

**Summary**:
One line in a Note's front matter saying what the Note is about. Searched
together with its aliases; written by Oni for main Notes, not for logs.
_Avoid_: abstract, description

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
Rollover, idle time and archive trigger updates, subject to the background usage limit. General conversation has one too,
though it is not a Space.

**Trusted Source**

A source whose contents may enter a session without tainting it. The user maintains site and sender rules in
`Oni — Trusted Sources.md`. Restoring email permission releases only emails held by this mark.

**Thread**

An internal transcript record for a Space session or background job. A Space can span many sessions over time.

**Chat**:
A conversation held with the on-device Oni inside v1's iPhone app, which is not ported.
Stored only on the phone, uses only the five Vault tools, and cannot become a
Thread or move to the Mac. The Mac phone endpoint uses the Stream.
_Avoid_: thread, conversation

**Detached turn**:
A turn started from the iPhone app that the Mac keeps running if the phone's
connection drops. The stream is only an observer; the app finds the
finished answer, or a gate waiting for it, when it reopens. Dashboard turns also continue after disconnect.
_Avoid_: background job, queued turn

## The engine, the tools and safety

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
The transcript is Oni's own, so no context is lost.

**Handover**:
What Claude had already done for a message when Codex took it over: each call with its outcome.

**oni-tools**:
The standalone MCP server (127.0.0.1, streamable HTTP) holding all of Oni's tools. The
Claude engine and the `oni` terminal launcher mount it; for Codex, Oni calls it itself.
_Avoid_: plugin, skills (those are instruction files, not tools)

**Tainted turn**:
A turn in which raw untrusted content (web page, email, message) reached the main
agent. A tainted session loses standing email permissions. Reading the
Vault never taints.
_Avoid_: unsafe, dirty

**Quarantine reader**:
A tool-less subagent that reads untrusted content and returns only a summary or
structured data, so the main agent never sees the raw text.

**Lesson**:
A rule about how to work that Oni wrote itself, from a correction by Mohit or a repeated mistake. At most
forty are part of its instructions. Facts about Mohit are not lessons; they go to the Vault.
_Avoid_: memory, preference

**Skill**:
How to do one kind of job, written by Oni after it worked: steps, check, known problems, scripts. A method, never a permission.
_Avoid_: lesson (one rule for every conversation), Route (Stage's steps for one goal)

**Route**:
The steps that worked for one kind of goal in one app or on one site, which Stage does again without asking a model
as long as every control is still where it was.
_Avoid_: recipe, macro, plan (a plan is what the model makes)

**Media Library**:
`~/Documents/OniMedia/` — generated images, audio, video and trained models, each with a
sidecar JSON (prompt, engine, cost, thread). Separate from the Vault, which holds Notes.
_Avoid_: vault, workspace

**City**:
The dashboard's picture of the Vault and of Oni's tools. A building is one Note; its height comes from its links and its
windows from its length. A Note keeps its plot when others come or go.
_Avoid_: map, atlas, graph

**District**:
The part of the City that holds the Notes of one Space, or of one folder that belongs to no Space.
_Avoid_: territory, region

**Downtown**:
The middle of the City: ten towers, one for each group of Oni's tools.
_Avoid_: harbours, ports

**Scenery**:
Everything in the City that stands for nothing: water, hills, trees, outskirts, and all traffic. It has no names, none of its
buildings has lit windows, and it is never magenta.

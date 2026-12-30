---
status: accepted
---

# Maximum capability by default; prompt injection is handled by a taint gate and a quarantine reader

The main agent has Claude Code's full built-in tools with no per-call prompts. Web access is the
exception: the main agent is denied WebSearch/WebFetch (a PreToolUse hook AND `can_use_tool`), and
a `researcher` subagent with only those two tools reads the internet and returns a summary.

When raw untrusted content nevertheless reaches the main agent (a fetched page, an email or
iMessage read, network-egress Bash), a PostToolUse hook marks the turn **tainted**. While tainted,
outbound or irreversible actions (spend money, delete, run shell, write outside scratch, run
Claude Code/Codex/shortcuts) pause for one click. Sends (email, iMessage, posts) ALWAYS ask and are
never voice-approvable. A clean turn is unguarded.

**Vault reads never taint**, even imported notes: Mohit's explicit call, against the risk that a
note someone else wrote carries an injection. `notify_me` is exempt from the send rule only because
its recipient is fixed by configuration and is not an argument.

**Why not guard everything:** v1's confirmation fatigue; the guard is placed where an injected
instruction can do damage (the outward/irreversible edge), not on every call. See `policy.py`.

**Update:** taint now belongs to a Space's session and lasts until it rolls over or Mohit clears it
([ADR 0011](0011-spaces-replace-threads.md)). Shell commands also run in a macOS sandbox, in a clean session too
([ADR 0012](0012-macos-holds-every-shell-command.md)).

**Update:** since 2026-12-30 the researcher also has `Read`, for the pictures and PDFs that WebFetch saves on disk and cannot read itself.
The gate refuses it every other file, links included, so it still holds nothing private that a page could ask for.

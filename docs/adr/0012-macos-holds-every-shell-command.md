---
status: accepted
---

# macOS holds every shell command; the gate only decides what to ask

ADR 0008 put the defence at the edge where an action leaves the Mac, and read a shell command's text to find that edge. An
adversarial review (2026-12-22) got past it with commands whose text looks harmless: a glob instead of a file name, an address in
pieces, a process that detaches itself. One added a line to Trusted Sources, one could have clicked its own approval card.

So every shell command, on both engines and in `oni launch`, runs under `sandbox-exec` with one profile
(`engine/sandbox.py`): allow by default, and deny what would get around Mohit's click. The list of places is in
`protected.py` and the file tools obey the same list. Codex's commands are started in it by Oni; Claude Code starts its own
through `CLAUDE_CODE_SHELL_PREFIX`, a documented setting that the model neither sees nor controls.

**Why deny rules and not a closed box:** ADR 0008's maximum capability stands. A box that lists what is allowed breaks a new
tool every week, and each breakage teaches Mohit to click without reading.

**Why other apps are closed by default:** Apple events act as Mohit, outside any sandbox, and can open a web address with data
in it. A command that says it needs them asks, and one that hides them is stopped.

**Why Trusted Sources has a record of its own:** Mohit edits the note in Obsidian, so its text cannot prove who wrote a line. New
lines count once he says yes on a card.

**Costs:** programs with their own sandbox need it switched off or fail, `sandbox-exec` is marked deprecated by Apple (Oni
refuses to run commands if it ever disappears), and the network stays open. The guide, section 7, lists what this does not stop.

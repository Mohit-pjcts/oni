# 0015. Oni changes its own code, in a copy, and takes back what does not come up

Accepted 2026-12-23. Until now Oni's code was closed to it: a file edit asked, and a shell could not write there.

Mohit asked for it. Oni works in a git worktree in its data folder. Only its file tools can write there, so every edit passes the gate.
When it is done, the checks CI runs have to pass inside the shell's sandbox. The change then waits until no answer is being written,
goes into the folder Oni runs from, and what changed is restarted. If Oni does not answer well within a minute, the commit is
reverted and the old code started again. Mohit gets a message either way. Oni pushes nothing.

Two kinds of change wait for a click. One is a change to what keeps Oni in bounds (the gate, the sandbox, approvals, trust, caps, and
their tests): code that can rewrite its own limits has none. The other is any change made while text from outside was in the
conversation, because a web page must not be able to write Oni's code. New packages, keys and CI stay closed.

Tests show that a change does no harm that is tested for, not that it is good. Every change is one commit, so it can be read and undone.

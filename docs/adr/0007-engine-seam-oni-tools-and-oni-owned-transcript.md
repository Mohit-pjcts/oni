---
status: accepted
---

# One tool server and an Oni-owned transcript keep the engine replaceable

All Oni tools live in one standalone MCP server, `oni-tools` (streamable HTTP, 127.0.0.1 only),
not in the engine process. Oni's own thread store holds the conversation; the engine's session id
is kept only to resume on normal turns (so prompt caching keeps working), and the transcript is
replayed into a fresh session when the session is lost or the engine changes.

**Why:** the same tools then serve the dashboard backend, the `oni launch` terminal session and a
future Codex engine, and a Claude rate limit need not lose context (the next turn replays the
transcript into the other engine). The seam is `oni.engine.base.Engine`.

**Trade-offs accepted:** two transcripts to keep consistent; per-engine event and trace adapters;
while both engines are supported, only features they share. Phase B (a Codex brain with automatic
failover) is designed for but NOT built; it is the hedge against the subscription-terms risk in
ADR 0006, so do not remove the seam as "unused".

**Update, 2026-12-22:** Phase B is built. Codex answers while Claude is at its limit or signed out, with the same tools and the
same gate (`engine/codex.py`, `engine/failover.py`, `engine/gate.py`).

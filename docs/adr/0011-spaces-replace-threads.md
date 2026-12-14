# 0011. Spaces replace threads

Accepted 2026-12-14

Choosing a conversation before asking a question made the user manage context. Long conversations also made
unrelated requests compete for the same context window.

Oni keeps one chronological Stream and routes each request to a flat Space defined in a Vault home note.
A tab pins the destination. Corrections and pins teach the local router through removable examples.
General chat has its own destination. Jobs retain separate transcripts and surface approvals in All.

Each Space serializes requests, with three concurrent turns across Spaces. The scheduler links replies to
message IDs and lets callers follow the same item across queue moves. Sessions roll over after roughly 20,000
tokens of growth. A Working Log and recent exchanges seed the next session. Older exchanges remain searchable.

This adds routing mistakes and interleaved replies as failure modes. The dashboard shows the destination,
quotes overlapping requests and lets the user re-file completed work without running it again. The thread
store remains an internal session store. The Mac serves Stream controls and traces over loopback.

See the [approved decisions](../plans/spaces.md).

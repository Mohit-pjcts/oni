---
status: accepted
---

# The iPhone app prefers the Mac's Oni and falls back to the on-device API-billed Oni

When the Mac is reachable over Tailscale the phone talks to the v2 backend (subscription-billed,
full tools). When it is not, it falls back to v1's on-device Oni, which uses a Console API key held
in the iPhone Keychain and only a Vault replica. Kept as v1 has it (decision 14, reaffirmed 22).

**Why:** a phone that cannot reach a sleeping Mac should still answer. **Cost:** the fallback is the
one place that still bills per token, and its security posture is v1's ADR 0004/0005 (no app lock,
no Face ID on approve). Not yet ported: the iPhone app is a wave-A6 item.

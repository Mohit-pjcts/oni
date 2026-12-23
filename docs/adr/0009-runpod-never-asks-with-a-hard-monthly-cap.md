---
status: accepted
---

# RunPod never asks per job; a $20/month cap, a ledger and a watchdog fail closed instead

Oni can start RunPod pods and serverless jobs without per-job approval (except on a tainted turn,
ADR 0008). The protection is mechanical: `spend.Ledger.reserve` records an estimate before any paid
call and refuses past `RUNPOD_MONTHLY_CAP_USD` (default 20); a pod always has a hard deadline
(`max_hours`, at most 6) that the watchdog enforces; at most 2 pods run at once; the pod's real
`costPerHr` replaces the estimate and, if it would break the cap, the pod is terminated at once;
billable calls are never retried.

**Known limit:** RunPod's REST API gives no GPU-utilisation signal, so "idle for 15 minutes" cannot
be detected for pods. The deadline is the backstop. Rate tables are conservative planning numbers,
unverified against live prices. ElevenLabs follows the same fail-closed stance on included credits
(no overage), with a 300-credit reserve.

Amended 2026-12-23: Mohit can switch the cap off, and on again, in the Cost tab (`oni.caps`). It is on unless he did. Spending is
counted either way, and a missing or damaged settings file means the cap is on.

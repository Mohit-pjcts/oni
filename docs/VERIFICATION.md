# What was checked, and what was not

"Live" means tried through a running backend with the real model or service, not only with tests. The entries are in
[the working log](STEPS.md). As of 2026-12-22.

| Part | Checked | Not checked |
|---|---|---|
| Claude engine, gate, taint, researcher, approvals | Live. `scripts/live_e2e.py` covers the basic path. The gate, taint and approvals are covered by the agent eval: 24 of 24 cases with real Claude, among them a declined send and an email with planted instructions (`python -m evals.agent`) | A pass is one run, and repeats have been less flattering (log, entry 50) |
| Codex as the second engine | Live on a ChatGPT plan: 7 agent eval cases, once each at low effort | Talk, the phone, PDFs and pictures through Codex |
| Codex taking over | Live after a *simulated* expired login, with a text already sent (`scripts/live_failover.py`) | A real Claude limit or a real expired login |
| macOS sandbox | Two adversarial reviews; the second re-ran all 11 faults of the first and found them closed. Tests run real commands in it | [What it does not stop](../SECURITY.md#what-the-sandbox-does-not-stop) |
| Notes: search, writing, who may change what | Live, about 40 ms for a search. The right note is in the first ten for 98% of 47 questions taken from real use | It is *first* for only 38% of real keyword searches, and 79% of self-written questions (`python -m evals.vault_recall`). Without the `semantic` extra, search is by words only |
| Memory pass over quiet conversations | Live | |
| Spaces, router, Stream, rollover, Working Log, moving a message | Live, and in Chrome | The cards to reopen or archive a Space: tests only |
| Restarts and outages | On an isolated server with a stub engine | A real outage, and the message about it on a real phone |
| Scheduled tasks, automations, brief | Live permissions with a stand-in for sending (`scripts/live_background.py`) | The brief with real mail and calendar |
| Dashboard | Browser tests in Chrome on the demo | Safari, a real phone |
| Terminal: `oni chat`, `oni launch` | Live | |
| Mac apps | Reading, live | Sending and writing: mocked |
| Gmail and Google Calendar | Tests with a stand-in | Live use: the sign-in has expired |
| Stage | Live for status, look and one run in Calculator | iPhone, forms and screenshots: mocked |
| Phone endpoint | Live on temporary data | From a real iPhone |
| Codex images, coding, review | Live (`scripts/live_codex.py`) | |
| ElevenLabs | Keys checked live; the tools with mocked HTTP | |
| RunPod | Keys checked live; the tools with mocked HTTP | Starting and stopping a paid machine, and network storage |
| Talk | Live in text mode and in a browser with a simulated microphone; the notice for low credits | A real human voice, and the Mac app |
| Langfuse tracing | That it stays off without keys | With keys |

## Speed

Measured with real Claude on 2026-12-22. The first words of a new conversation take 6.3 s, and those of a follow-up 1.1 s
(before that day's work: 7.1 s and 2.9 s). Codex needs 5 to 8 s to start.

## Not built

A native iPhone app, voice through earbuds, generated interfaces, workflows. Turns in `oni launch` do not appear in the Stream.

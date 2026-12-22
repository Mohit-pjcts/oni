# Better Oni: baseline, results and ranked plan

Written on 22 December 2026, after the measuring and the durability work, and kept as it was then. The plan was approved and most
of it is done: the working log, [entries 51 to 55](../STEPS.md), has the results. Note ranking and sending simple requests to Haiku
were tried or measured and dropped.

## Baseline and results

| | Before | Now | Goal |
|---|---|---|---|
| Failed scheduled runs recorded as done | 4 of 4 | none in tests | none |
| Outage noticed and reported | no | yes, one message at each end (isolated server, stub engine) | the same, live |
| Message cut off by a restart | silently lost | marked, tools listed, never repeated | the same, live |
| Backend tests | 315 pass, 2 fail | 573 pass | green |
| Ruff / mypy | 29 issues / not used | 0 / 0 | 0 / 0 |
| CI | none | green | green |
| Agent eval, one pass | 22 of 22 (partly luck) | 20 of 22; both failures also occur on old code | 22 of 22, repeated |
| Calls with bad arguments (agent eval) | 9 of 90 | 12 of 78 | under 2% |
| First sign of life / first text (agent eval, median) | 3.4 s / 7.4 s | 3.4 s / 7.2 s | 2 s / 3.6 s |
| First text in real Space turns (median) | 10.4 s | not deployed | 5 s |
| Fixed overhead per fresh session | 20,950 tokens | unchanged | about 15,000 |
| Best note ranked first, keyword questions | 38% | unchanged | clearly higher on the held-out set |
| JavaScript on first open | 1,984 kB | unchanged | under 990 kB |

Bad arguments, speed, cost, ranking and the dashboard have not been worked on yet. The 9 to 12 difference is noise or a
small worsening; the samples cannot tell.

## Ranked plan

Ranked by what Mohit would notice, against effort and risk.

| # | Change | Moves | Effort | Risk |
|---|---|---|---|---|
| 1 | Load the 8 most used tools up front, and drop Claude Code's bundled skills to pay for it (2,494 tokens in, 2,392 out) | Bad arguments; one wasted model request (1.4 to 2.3 s) each time | Small | Low |
| 2 | Show words as they are written, and keep a Space's Claude process alive between messages | First words after about 1 to 1.5 s in a running conversation, about 2 s when warmed up first | Medium | Medium: the live process must carry the taint state and permissions of its own session only |
| 3 | Answer first, file second; hide the built-in question tool Mohit never sees; say "nobody answered" when an approval times out | The lost-answer fault; agent eval | Small | Low |
| 4 | The new dashboard in the chosen direction: one design system, every tab and state, both themes, phone, keyboard, command palette, smaller bundle, browser tests | Everything Mohit sees | Large | Medium |
| 5 | Give background jobs only the tools they use, and drop built-ins Oni never needs | About 28,000 tokens per job, 27% of a session's fixed overhead | Small | Low |
| 6 | Better ranking of keyword questions, tuned on one half of the set and judged on the other | 38% ranked first (98% are already in the top ten) | Medium | Low |
| 7 | Send simple requests to Haiku, and show in the Cost tab what uses the limits | About 1/17 of the cost and twice the writing speed for those | Medium | Medium: Haiku is weaker on some cases, so only the kinds that pass the eval |
| 8 | Repo: invented names in place of real ones, README, diagram, docs index, split the large files, group the routes, remove dead code, vitest 4, description, changelog, first release | The front page | Medium | Low |

Order of work: 1, 3 and 5 together, then 2; the dashboard alongside; then 6 and 7; the repo last, because its screenshots
need the new dashboard, except the real names, which go first. Each change is measured again and reverted if its number
does not move.

## Dashboard direction

Three working prototypes of the main screen are on local branches `design-a`, `design-b` and `design-c`.

- **A, Running stitch:** keeps the three panes of decision 21, with the conversation largest. Safest, least distinctive.
- **B, Indigo thread:** the conversation is the page, steps sit in the margin, the graphs open on request. Best to read.
- **C, The Atlas:** the Vault as a relief map, with each step numbered on the map and in the reply. Most memorable, most
  work.

Recommendation: **C, with a reading mode** that hides the map. B and C both change decision 21. The map's data is served to
this Mac only, so on a phone C shows the conversation without the map until that rule is reviewed. C has not been tried on a
Vault as large as the real one; that test comes first, and B is the fallback if it fails.

## Left out on purpose

- Loading every tool schema up front: it fixes the arguments too, but triples a cold first call (19,364 to 59,122 tokens).
- Moving all of Oni to Haiku: cheaper and faster, weaker on the eval.
- A second search database or a hosted one: the right note is already in the top ten, so ranking is the problem.
- A native phone app, new integrations and new tools: the brief says to deepen what exists.
- Rewriting history to remove names: `CLAUDE.md` forbids it. A fresh public repo is the usual way round it.

## Decided by Mohit (2026-12-22)

1. Direction **C, the Atlas**, with a reading mode. The tools along its border were far too small: they grow a lot.
2. The order of work is Claude's to choose.
3. Codex takes over when Claude's login expires as well as at the usage limit, and can do everything Claude does.
4. No licence for now.
5. `better-oni` merges into `main` once everything is done.

Still open: deleting background-job records after 30 days (off until Mohit says yes), and when the live servers move to the
new code. Only Mohit can sign in to Google again: Gmail's sign-in has expired and most Google Calendar calls fail.

## Known gaps

- Never tried: a real login failure, a real outage iMessage, real Codex errors, Safari, a real phone.
- An older process cannot use a store the new code has migrated, so both servers must restart together.
- A failed or interrupted message is not marked as such in the dashboard after a reload.
- A message is saved only once its Space is chosen, which can now take at most 10 s.

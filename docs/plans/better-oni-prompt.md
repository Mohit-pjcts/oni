# Prompt: make Oni excellent (backend, frontend, repo)

Paste everything below the line into a fresh Claude Code session opened in this repo.

---

Make Oni excellent in three areas: a backend I can rely on, a dashboard I love opening, and a GitHub repo that looks
like careful professional work. I use Oni every day, so judge each change by what it does for me. Fix and deepen what
exists before adding features. When goals conflict: dependable, then accurate, then fast, then cheap.

## Start here

Read `CLAUDE.md`, `PLAN.md`, `docs/plans/spaces.md`, `CONTEXT.md` and STEPS.md from entry 40. Trust the code over the
docs. The numbered decisions in both plans stand. If one is holding Oni back, show me the evidence and let me decide.

The facts below were measured on 22 Dec 2026. Re-check one before you build on it.

## Part 1: Backend

**Durability**
- The Claude login expired from 19 to 21 Dec: 806 of 944 recorded turns failed. 799 were the memory pass
  (`writeback_sweep.py`), retrying about once a minute. The daily brief failed three mornings running. I wasn't told,
  and `/health` always returns `"status": "ok"`.
- `TaskRunner.run_due` marks a scheduled task `done` when it is submitted, even if the turn then fails.
- Background jobs leave a Thread behind each time. `WritebackSweep.due()` looks at the newest 200 Threads of any kind,
  and 197 of those are old memory-pass Threads, so a quiet conversation can be skipped.
- Two tests in `tests/test_background.py` fail because they mix a fixed date with the real clock.

*Done when:* an outage is its own state that pauses background jobs with backoff, shows in `/health` and the dashboard,
and sends me one iMessage when it starts and one when it clears, without needing Claude. Nothing says done until it is.
Failed tasks and briefs tell me. Stores don't grow without limit. A restart in the middle of a turn loses nothing silently.

**Accuracy**
- 10 of 65 `search_vault` calls failed on bad arguments, 9 of them missing `query`. Other tools do this on first use too.
  `policy.py` blames lazily loaded tool schemas; confirm that first.
- The right note is in the top 10 for 98% of real Vault searches, but first for only 38% of keyword-style ones.
- Nothing tests Oni as an agent: choosing the right tool, finishing the job, admitting when it couldn't.

*Done when:* argument failures are close to zero, the right note comes first clearly more often on the held-out set, and
an agent eval of about 20 realistic requests passes, including ones where the right answer is "I couldn't" or "that's
not in your notes".

**Speed**
- Across 76 Space turns, the first text took 10.8 s at the median and 46.5 s at p90. The first sign of activity took 4.7 s.
- Text arrives in whole blocks; partial streaming is off.

*Done when:* I see a response start within about 2 s, words stream as they are written, and median time to first text is
at least halved. If the engine makes that impossible, show me where the time goes.

**Cost** (Oni runs on my subscription, so cost means how fast I use up my limits)
- A fresh session's first call is about 25k tokens before any real work, mostly system prompt and tool schemas.
- Every Space turn uses Sonnet, however simple. At API prices the median Space turn is about $0.18, and a memory pass
  about $0.006.

*Done when:* the fixed overhead is clearly smaller, simple requests take a cheaper path with no drop in the agent eval,
prompt caching is confirmed to work across turns, and the Cost tab shows what is using my limits.

## Part 2: Frontend

I want it enjoyable, impressive, seamless and beautiful: a tool made with taste, never a template.

What I see today:
- The conversation, which I use most, gets about a quarter of the window. The two graphs get the rest.
- In a headless capture both graph panes were empty, with no loading or empty state. Check this in a real browser.
- A scheduled task shows me its whole internal prompt and raw tool output such as `{"result":"Notified Mohit."}`.
- At phone width (390 px) the layout breaks: panes run off the screen and the message box is unusable.
- The main bundle is 1.78 MB with no lazy-loaded tabs. The other tabs look like a different app from the main view, and
  Background and Media still use `legacy.css`.

What I want:
- **One design system.** Shared tokens for colour, type, spacing, elevation and motion, used on every tab, in light and
  dark. Retire `legacy.css`.
- **The conversation comes first.** Easy to read, with streaming text, plain-language tool activity and the details one
  click away. Decision 21 set the three-pane layout, so show me alternatives before you change it.
- **It feels instant.** Messages appear as I send them, tabs switch without a flash, and drafts, scroll position and
  panel state survive. Reconnecting is invisible.
- **Every state is designed.** Loading, empty, error, offline, waiting for approval, and first run.
- **Motion with a purpose.** The live graphs are Oni's signature: make them striking while Oni works and quiet
  otherwise. Hold 60 fps and respect reduced motion.
- **Keyboard and phone.** A command palette, sensible shortcuts, visible focus, WCAG AA contrast, and a phone layout
  designed for the phone.
- **A few delightful details**, chosen with restraint.

Use the `frontend-design` skill, then `design:design-critique` and `design:accessibility-review` on the result. Before
building, show me two or three distinct directions as screenshots of the real main screen with invented content, and
say which you would pick. Once I choose, apply it everywhere.

*Done when:* every tab and state has been checked in a real browser at 1440, 1024 and 390 px in both themes, there are
no console errors, the initial bundle is at least halved, and the main flows have browser tests.

## Part 3: GitHub repo

- **Privacy first.** The repo is private, but real people's first names are in `STEPS.md`, source and tests. Replace them
  with invented ones and check for other personal details. Git history will still hold them, and `CLAUDE.md` forbids
  rewriting it. Before the repo ever goes public, give me the options. Never change its visibility yourself.
- **README.** In 30 seconds a stranger should understand what Oni is, see it (a good screenshot or short GIF with
  invented data), and grasp why it is interesting: the taint gate, quarantine, Spaces, engine failover. Then an
  architecture diagram, a quick start that works from a clean clone, and an honest status. Move the long verification
  table into `docs/`.
- **Automation.** GitHub Actions for backend tests, Ruff, type checks, frontend tests and build, and secret scanning.
  Add a Python lockfile, frontend linting, pre-commit hooks and Dependabot. Fix the 29 Ruff issues properly.
- **Structure.** Split files that do too much (`mac_tools.py` is 1,243 lines, `A2UIRenderer.tsx` 1,000,
  `KanbanBoard.tsx` 799) and group the 43 routes in `server.py`, without changing behaviour. Remove dead code after
  checking it is unused; `landing-hero.mp4` and `OniGreetingCloud.tsx` look like candidates.
- **Docs.** One clear index, no stale or duplicated pages. Keep `STEPS.md` as the build log but out of a visitor's way.
- **Finish.** Description, topics, social image, SECURITY.md, a changelog and a tagged release. There is no licence: ask
  me which one I want.

*Done when:* a fresh clone installs, tests and builds using only the README, CI is green, and nothing on the front page
looks unfinished.

## Order of work

1. **Measure.** Add `evals/scorecard.py` (reads `~/.oni` read-only, prints aggregates only) and the agent eval, using fake
   outbound tools and a temporary Vault. Record the baseline, and take "before" screenshots of every tab.
2. **Fix durability** and get CI running. Go ahead without asking me.
3. **Stop and show me** the baseline, the durability results, the design directions, and a ranked plan for the rest in
   `docs/plans/better-oni.md`, including what you chose to leave out.
4. **Build what I approve** in small steps: test, change, measure again, check it live, log it in `STEPS.md`, commit,
   push. If a change doesn't move its number or make a visible difference, revert it and log why.
5. **Finish with a fresh look.** Use Oni for real tasks as if you were me, and look at the repo as if you were a stranger.
   Fix what bothers you.

## Limits

- Follow the git, secrets and verification rules in `CLAUDE.md`. No real messages, note titles, names or handles in code,
  screenshots, logs or commits. Private eval data stays in `evals/private/`.
- Never weaken a safety gate for speed or looks. Sends still ask, taint still holds, and Oni can't untaint itself.
- Ask before you message anyone but me, start a paid RunPod or ElevenLabs job, write to my real Vault, or delete anything
  from `~/.oni`.
- Test on a separate instance with its own ports and data. Restart my running servers only when no turn is active, and
  tell me when you do.
- Evals use my subscription, so keep runs small and stop if the 5-hour window passes 70%.
- No new paid services and no backend framework change. A new dependency must earn its place.

## Reporting

Start with what is different for me, then before and after numbers and screenshots, then what you couldn't verify or
fix. Say "live-verified" only for what you ran through the real backend. If something got worse, say so.

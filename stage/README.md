# Stage

**Stage is two things your Mac can do for you, built at HacKU 2026 and now part of Oni:**

* **Backstage**: tell your Mac what to do, and coloured AI **agents** do it inside your real apps, in **background windows**, while you keep working. Code does what it can; for the rest Stage asks Oni.
* **Onstage**: ask about anything on your screen, and it **answers out loud while it draws on your screen** (rings, arrows, underlines on the exact controls). "How do I…" becomes a step-by-step lesson.

Backstage, in short:

* One command can become several tasks: each gets its own **agent** (a named, coloured cursor), bound to one app window, and the agents run **in parallel**.
* The agents read windows through the macOS **accessibility tree as text**: no screenshots in Backstage (Onstage takes exactly one, when you ask).
* **Stage has no model and no API key of its own.** What code cannot decide it asks Oni, which answers on your plans: about **1 s per screen**, nothing per question. Every question is logged with its reason.
* If it isn't sure, the agent **stops and says so** instead of guessing.
* **One hotkey for everything, and it goes through Oni.** Hold **Control + Option** and say it (or tap to type): your words and a screenshot of your screen go to Oni's supervisor, which decides who does it — Backstage for a job in your apps, Onstage for a question about the screen, or any of Oni's other agents (calendar, vault, email…) — and Stage speaks the answer.

## Inside Oni

Oni (the assistant this folder lives in) uses Stage through `backstage` and `onstage`, next to coding_agent,
research_agent and the rest. **Oni plans, Stage's agents carry the plan out** (2026-10-05). Alone, the engine does one
clear job in one app well, but it can't carry a value from one app into the next or recover when a step fails. So Oni's
supervisor, which is already a model in the loop (no extra call), does that part: it works out the steps, which app each
needs, what one step needs from an earlier one, and the wording of any text, and sends Backstage a list of small
tasks. Stage's own command planner (the part that splits one sentence into tasks) is skipped for these runs; each task
still goes through the same compilers and checks. See `src/oni/tools/stage_tools.py` for Oni's side.

| Oni | Stage endpoint |
|---|---|
| `backstage` | `POST /api/run {tasks: [{app, goal}], purpose, clientRunId}`, then the long poll `GET /api/runs/{id}?since=&wait=` |
| `backstage_look` | `POST /api/look {app}`: the text in an app's window, nothing touched |
| `backstage_screenshot`, and automatically on a stalled or failed task | `POST /api/shot {app, windowId?}`: a picture of that ONE window (by its id, so what covers it is not in it), plus a Save / Open panel in front of it; JPEG, longest side 900 px |
| `onstage` | `POST /api/explain {question, skipApps}` (a lesson word — next/back/repeat/stop — takes no screenshot) |
| `stage_status` | `GET /api/state` (also says when the Mac's screen is locked) |
| `stop_backstage` | `POST /api/stop` (`{runId}` stops just that run) |
| `iphone`, `stop_iphone` | `POST /api/phone/run {goal, clientRunId}`, the long poll `GET /api/phone/runs/{id}?since=&wait=`, `POST /api/phone/confirm {runId, approve, seq}`, `POST /api/phone/stop` (below) |

**`POST /api/run {tasks}`** takes 1 to 8 tasks (send `tasks` or `command`, not both):

* `app` is an installed app, found strictly, so a sloppy name never works in a different app: its exact name in any case
  (`calculator`), a short name people use (`Brave`, `Chrome`, `Word`, `Excel`), or a whole word of a longer name when only
  one installed app has it (`Settings` is System Settings; `System` is two apps, so it is unknown). A name that merely
  contains an installed one (`Photoshop` is not Photos, `Safari browser` is not Safari) or starts like one (`Calc`) is
  unknown too. If a name matches nothing, nothing starts: the reply lists the unknown names and, for each, the installed
  apps that look closest. (`{command}` and the hotkey keep the forgiving match.)
* `goal` is one concrete job in that one app, with every value spelled out: "compute 2026 minus 1911", "go to
  news.ycombinator.com and tell me the title of the top story". Text for an agent to type goes last, after `that says:`:
  everything after the colon is typed exactly as written, apostrophes, quotes and line breaks included. Two things end
  it: ` Then: `, which is how Stage joins a sentence's clauses for one app (`{command}`), so keep that out of the text;
  and a closing instruction that follows a full stop, `!` or `?` and starts with a lowercase "and tell me …", "and then
  tell me …" or "then tell me …", which is read as part of the goal and not typed. A sentence of the text that starts
  "Tell me …" is text ("Running late. Tell me where you are." is typed whole), and so is any "tell me" inside a sentence.
* Tasks in different apps run at the same time. Tasks in the same app run one after another, in the order given, each as
  its own agent with its own check and answer. (`{command}` merges a sentence's clauses for one app into a single goal.)
* `purpose` is an optional label for the panel, shown as `purpose — 1. goal [App] 2. …`.
* `{command}` works as it always did. The hotkey and the panel use it, and Stage's planner splits the sentence.

**`POST /api/look {app}`** returns `{app, window, lines, truncated}`: the text an agent would read in that app's biggest
window, this desktop's first, else one on another desktop (at most 400 lines and 8,000 characters), without clicking, typing or starting an agent, in a second
or two. A running job doesn't block it. Oni uses it to read a whole list or page (an agent answers in one short line),
to see an app before planning a step on it, and to find out why a task failed. The app must already have a window open,
and `app` is found as strictly as in the tasks form.

**`POST /api/shot {app, windowId?}`** returns `{app, shots: [{kind: "panel" | "window", title, mime, data}]}` (base64, no `data:` prefix): the window the task worked in (`windowId`, which run summaries now carry per task; else the app's biggest window), never the screen, and the open Save / Open panel first when there is one (it is a window of its own). Read-only, never blocked by a running job. `src/shot.ts`.

**No approval cards, by your choice** (2026-10-05): Oni calls Backstage and Onstage at once. What stands between a
command and your apps is the in-code safety below (it can't be talked past by a prompt), which is why it was hardened
before the cards were removed.

* **Live progress.** Each Backstage agent shows up in Oni's activity graph while it works (the long poll answers the
  moment a run changes: no polling).
* **Replays are safe.** Oni sends its tool-call id as `clientRunId`; a replayed request gets the original run back, never
  a second run in your apps. A cancelled Oni turn stops its own run, not one you started with the hotkey.
* **Onstage skips Oni's own window** (`STAGE_SKIP_APPS`, default `Oni`): you just asked there, so it's
  in front, but you're asking about the app behind it. It never borrows a screenshot you took with the hotkey, and from
  the iPhone it says no (you're not at the Mac to see the answer).
* **Access.** Every launch writes `~/Library/Application Support/Stage/server.json` (readable by you only: port, a fresh
  token, pid). Every API route and the overlay's socket need that token, so another local process or a sandboxed app
  can't start agents or get your screen described through Stage. Oni and the overlay read the file themselves.

## Web forms (Google Forms, Microsoft Forms, any page of questions)

Oni fills forms through `form_open` / `form_read` / `form_fill` / `form_press` / `form_login` (Stage's `/api/form/*`, `src/webform.ts`). Oni does the thinking: it reads the questions, finds each answer itself (the vault first, then the user; it asks for what it cannot find and does not invent personal details) and calls `form_fill` once with everything it has. Stage does what it is told and **reads every answer back from the page**, so a reply says which answers landed, which question or option was not found (with the real choices) and which required questions are still empty. `submit` is a separate call, made only when the user asked for it.

* **How:** Cua's browser tools (DevTools), not the accessibility tree. Every question is an element with a name, a type and a handle; text goes in with no keyboard focus involved, a choice is a click on the option's handle, a dropdown is opened to read its choices, and off-screen questions work the same. Clicks are background (synthetic) clicks, so the browser window is never brought forward by them. Measured on a replica of a Google Form: every field, a dropdown, eight tick boxes, two pages and Submit, about a second per field; the accessibility route through the everyday Brave left the dropdown unreachable and reported typing that never arrived as done.
* **Whose browser:** the agent's own window (a Chrome profile named `oni-agent`, kept under `~/Library/Application Support/CuaDriver/BrowserProfiles`), not your everyday Brave. A form that needs an account: Oni calls `form_login`, the window comes forward, you sign into Google or Microsoft there **once**, and the login is kept (Chrome writes cookies to disk every few seconds, so wait a moment before the browser is closed). Attaching to your everyday profile instead needs a daemon-wide "existing-profile" grant that lets any local process drive every site you are signed into; that is your call, so it is not switched on.
* **Addresses:** public http(s) only, by the same rules as every other address Stage opens. `STAGE_FORMS_ALLOW_LOCAL=1` lets a developer's own test page through.
* **If a browser of that profile is already running** (a crash, an earlier run) Stage attaches to it instead of failing.
* **Not covered yet:** file uploads, date pickers that are not text fields, captchas, forms inside iframes from another site, and real Google / Microsoft forms have not been run (the test form copies their structure). A synthetic click can be ignored by a control that insists on a real one; the read-back says so rather than assuming.

**Messaging apps that ignore background typing.** WhatsApp drops key events posted in the background (the call says ok, the box stays empty), so for it Stage types the message as real keystrokes (the app comes forward for a moment) and presses the app's own Send button. Other apps that do the same can be added with `STAGE_FOREGROUND_TYPING_APPS="Discord, Slack"` (names, case-insensitive).

**Running it.** Copy `stage/.env.example` to `stage/.env` and add your keys. After that the Oni desktop app runs Stage for
you: it starts with Oni and stops with it (the hotkey and the overlay only exist while Oni is open). Its output goes to
`~/Library/Logs/PersonalAssistant/stage.log` (readable by you only: it prints the panel's address, token included). Set
`ONI_NO_STAGE=1` before launching Oni to skip that. To run Stage on its own (without the app), use
`bash stage/scripts/start.sh`; Ctrl+C stops it. Starting it again always replaces an older Stage, including one Oni
left behind after a crash.

**Changes from the HacKU submission** (`github.com/Mohit-pjcts/HackU`, `mac/`), all from a full code review in Oni: the
API above (run records with an owner, an outcome and their own Stop; summaries instead of full records; the long poll;
replay-safe runs; 400s for bad requests; the token; the `{tasks}` form and `/api/look`); Onstage's API path kept apart
from the hotkey's; the planner now splits "X in Calculator and Y in TextEdit" into two agents (it used to drop the
second app); and the safety fixes listed under [Safety](#safety-and-robustness-rules-in-code-not-prompts).

## iPhone apps, through iPhone Mirroring (`src/phone.ts`)

Oni's `iphone` tool does a job in any iPhone app (order food, book a ride, read something only an app shows) on the
real iPhone, through macOS's iPhone Mirroring window. Backstage's method can't work there: the mirrored screen is video,
with **no accessibility text** (`/api/look` reads nothing). So a phone run is a different loop:

* **Oni's careful model looks at a screenshot** of the window every turn (628×1386 px, the window's own 2x size) and says
  what to do: tap, swipe, scroll, type, keys, wait. Stage carries each action out through Cua, in the screenshot's own
  pixels (9 of 9 test taps on target, 1.3 s per screen).
  Apple's shortcuts do the rest: Cmd+1 Home Screen, Cmd+2 App Switcher, Cmd+3 Spotlight (the quickest way into an app).
* **It works in the foreground.** iPhone Mirroring ignores events posted in the background; real clicks, drags, scrolls
  and keystrokes reach the phone only while its window is in front on the current desktop (measured, STEPS.md 220). A
  run brings it forward, holds the Mac's screen while it works, and puts your front app back at the end. One phone run
  at a time.
* **It stops on the final screen.** It never makes the tap that places an order, pays, books or subscribes: it checks the
  items, options, address and total, then stops and reports the button and what the screen shows, with a picture of it.
  Oni shows that as a click-only card; approve and Stage makes that one tap and reads the confirmation, decline and
  nothing is tapped. Each final screen is answered by its number (`seq`), so an answer to one can never approve a later
  one. **This stop is the model's instruction, not a check in code**: there are no labels on the mirrored screen for
  code to read.
* **One run is one conversation** with Oni; its pictures are gone when it ends. A run gives up after 60 turns
  (`PHONE_MAX_TURNS`).
* **Apple's preconditions:** the iPhone locked and near the Mac, the Mac unlocked. iPhone Mirroring disconnects while the
  phone is in use, so a run started from the phone while you hold it can't work (earbud voice with the phone locked can).
  Passwords, codes, Face ID and payment sheets are yours: a run stops and says so.

## How it works

```mermaid
flowchart LR
    U["you: 'compute 76x49 in Calculator and<br/>write a reminder in TextEdit'"] --> D["dispatcher<br/>(code; Oni picks the app if none is named)"]
    D --> H1["agent Mint-3<br/>Calculator"]
    D --> H2["agent Red-7<br/>TextEdit"]
    subgraph LOOP["each agent, every step"]
        O["observe window<br/>(accessibility tree, text)"] --> P["perceive<br/>≤40 controls + screen text"]
        P --> J["next steps<br/>code, memory, or Oni<br/>(~1 s)"]
        J --> G{"confident?"}
        G -- no --> X["stop: 'not sure'<br/>(escalate, don't guess)"]
        G -- yes --> A["act in the background<br/>click · type · Enter · scroll"]
        A --> O
    end
    H1 & H2 --> LOOP
    LOOP --> V["verifier: code, then Oni<br/>done + answer, found on the screen"]
```

| Piece | What | Done by (default) |
|---|---|---|
| Dispatcher | splits the command into one task per app | code; Oni picks the app when none is named |
| Planner | concrete steps for the task ("click 7 → click Multiply → …") | compilers in code, then the steps that worked before |
| **Pilot** | reads the window and says what to do next, or that it is done | Oni's quick model; the careful one when a screen goes round in circles |
| Writer | free text for a field (only if the plan didn't give it) | the words you gave; Oni when they have to be written |
| Verifier | reads the window text: achieved? what's the answer? | code, then Oni; an answer must stand on the screen |
| Driver | [Cua Driver](https://github.com/trycua/cua) 0.32 (MIT): background clicks and typing, coloured session cursors | Cua, on the Mac (free) |

## Asking Oni (`src/mind.ts`)

`POST /stage/ask {system, user, answer, careful, talk}` on Oni (loopback only): the question, and the JSON schema its answer must fit.
Oni keeps Claude processes and wipes one before it answers the next question (`src/oni/stage_mind.py`). When Claude is at its limit or
signed out, Codex answers, more slowly. Without Oni, jobs that code or memory knows still work; the others stop and say why.

| The same screens, at the same moment (24 Dec 2026) | paid API, before | asking Oni |
|---|---|---|
| 12 made-up screens, twice | 22/24 right, 1.10–1.14 s | **24/24, 1.05 s** |
| 9 that need counting or comparing | 16/18, 1.10 s | **27/27**, 1.20 s |
| 10 more of those, not used while tuning | **20/20, 1.12 s** | 29/30, 1.24 s |
| a tap on a phone screenshot | 9/9, 2.5 s | 9/9, **1.3 s** |
| cost | about $0.001 a screen | part of the plan |

## 26 tasks across 19 real apps (5 Oct 2026, through Oni's bridge; with the paid classifier Stage used then)

Calculator (3), Safari (Wikipedia, Hacker News), Weather, Stocks, Maps, TextEdit (2), Finder (2 folder sorts), Dictionary,
Clock, System Settings, App Store, Notes, Reminders, Brave, Activity Monitor, Music, Podcasts, Font Book, Spotify,
Microsoft Word, and one command that ran three agents at once.

| | first run | after the fixes it found |
|---|---|---|
| correct | ≈19/26 (two wrong answers) | **23/26, no false "done"** |
| whole suite | $0.061 | **$0.035** |
| median task | 10.8 s | **9.4 s** |
| questions to a model | 22 | 14 |

Calculator ~6 s, Clock / Activity Monitor / Podcasts 2–3 s, three agents at
once 9.9 s. What the runs found and fixed is in `tests/live-fixes.test.ts` (one test per finding): search boxes that
never searched (a value set through accessibility fires no filter, so search boxes are typed and read back), a search
whose results were already showing, the top story answered with #3, a dictionary answering with the etymology, an LLM
answer from its own knowledge ("Apple makes Xcode" with no "Apple" on screen: answers to questions must now be on
screen), a screenshot reader saying "no results" while flagged found, bracketed sums sent to an LLM, and a web search
sent the whole sentence. The three that still fail stop without guessing: see Limits.

## The fast lane: clicks and typing straight through accessibility, Cua for the rest

Cua Driver puts every action through one input lane in its daemon: ~0.6 s per click, and two apps at the same time take as long as one after the other (measured: ×1.02). The same accessibility press sent directly takes **2–4 ms**, and two apps really are worked at the same time.

So clicks and text inserts in native app windows go through a small native helper (`native/FastLane.swift`, built automatically on first start), using the element the agent just read: it re-finds it by role, label and frame (within 3 points) and only then presses it or inserts the text. Everything else stays with Cua: reading windows, typing into web pages, keys, pixel clicks, launching apps, the foreground fallback, and **any action the fast lane can't do safely**:

* text is never inserted inside a web page (the page wouldn't notice the change), and only counts as done if the field's value really changed;
* an element that isn't exactly where the agent saw it, or that refuses the press, goes to Cua (logged as `[fast lane] … → Cua (reason)`).

Every press flashes a ring in the agent's colour where it happened (fast-lane actions have no Cua cursor). `FAST_INPUT=off` turns the fast lane off. It needs the Accessibility permission for the app that runs Stage (your terminal); without it, everything goes through Cua.

| Measured, same prompts (3 Oct 2026) | Cua only | fast lane |
|---|---|---|
| One click | 630 ms | 4–42 ms |
| Typing a line into TextEdit | 1,015 ms | 43 ms |
| "Clear the calculator and compute 128 times 37" | 12.1 s | **6.9 s** |
| Three agents at once (Calculator + TextEdit + Safari, prompt 11) | 15.4 s | **8.4 s** |

The remaining time per step is mostly reading the window (~0.15–0.4 s) and the question to Oni (~1 s).

**Browser windows** are read by the helper too (Safari 0.1–1.2 s instead of 2–3 s, Brave 0.02–0.3 s instead of 0.4–0.9 s), with the same elements, names and order as Cua's list. Clicks, typing, Return and drop-downs in a page then go to the very element that was read. Two limits decide when Cua takes over: Chromium browsers put a window that can't be seen to sleep, so keys are sent natively only while the browser is in front (Safari takes them anywhere); and any read or action that fails goes to Cua.

Every run is logged as JSON lines in `runs/<runId>/steps.jsonl`: the controls seen, the action and the timings.

## A model only where it's needed

| Job | In code | Oni is asked |
|---|---|---|
| Split the command into tasks | the sentence is split; the app is the one named, or a browser for web words | which app, when none is named |
| Plan | arithmetic → Calculator keys, look-ups → search URL, "write '…'", "titled 'X' with a, b, c"; then the steps that worked last time | per screen, when neither knows |
| Check "done" | something must be **new** on screen; computations must show a **new number**; folders are checked on disk | the rest; an answer that does not stand on the screen is refused |
| Free text | the user's own text | text that has to be written ("a packing list") |

## The hotkey: one way in, for Backstage and Onstage

Hold **Control + Option** and talk, or tap it and type. **Every request goes hotkey → Oni's supervisor → a sub-agent** (`POST /hotkey/turn` on Oni, `src/hotkey.ts` here): Stage sends your words, the screenshot taken at key-down and the front app/window, Oni's supervisor reads the screen and decides what to do, and Stage says its reply out loud. "Update these exams into my calendar" with a timetable on screen now ends up in Oni's calendar; "open Calculator and compute 3 times 4" still ends up in Backstage, because the supervisor delegates it there.

* **Kept in Stage, with no model:** words that control something already running: **stop** (cancels Oni's turn and the agents), a lesson's **next / back / repeat**, and **clear**.
* **One request at a time.** While Oni works on one, a second press says so instead of starting another. Oni itself also refuses (and says so) if the dashboard is mid-turn or waiting on an approval on the same thread.
* **Approvals are never given by voice here.** A hotkey turn that reaches a confirmation gate (send email, delete…) is declined on the spot, and the reply tells you which action was held back and to approve it in the Oni window. The screenshot is not kept in Oni's conversation history either (replaced by a one-line note).
* **When Oni isn't running** (or hasn't been restarted since this landed), the old local router (`src/router.ts`, below) answers, so the hotkey still works. It is used only when Oni could not have taken the request at all (connection refused, or no such endpoint): if Oni took it and failed, it is never run a second time locally. `STAGE_HOTKEY_VIA_ONI=0` forces the local router; `ONI_URL` points at a different Oni (default `http://127.0.0.1:8765`).
* If Onstage already spoke and drew its answer during the turn, the reply is not read over it.

**The local router (fallback).** A job (it starts with an action, "open", "compute", "write", "find", "organise", "play"…, or names an app as the place: "in Calculator") **starts the agents**; a question about the screen ("how do I…", "what does this do") goes to Onstage. Clear cases are decided by code in 0 ms (`src/router.ts`); an unclear one goes to Oni (about 1 s), and when Oni isn't sure it's treated as a question: explaining never changes anything, acting does.

Backstage says "On it." and a **card** appears in the bottom-right corner: for each app what was asked, what is being done, a clock, and the answer in full (or what went wrong). When it is finished the answer is read out in a sentence or two.

* **Stop**, **Close** and **Copy answer** are buttons on the card. Drag the card to any corner of any screen: it stays there from then on.
* While an app is worked in, the card shows a **picture of its window**, about once a second, even when it is covered. Click the picture to see all of it, **Hide window** to do without. macOS asks once for Screen Recording for Stage Overlay; with three jobs or more at once there are no pictures.
* An answer leaves after 20 seconds, a failure after a minute, neither while the pointer is on the card.
* The card never becomes the front window and is never in a screenshot. Rings show where something was pressed only when that window is the one you see there: work in a covered window or on another desktop leaves no mark on yours.
* Everything wears Oni's colours and type, light or dark with the Mac. `StageOverlay --pictures <folder>` (in `overlay/build/Stage Overlay.app/Contents/MacOS`) draws every state into pictures, with nothing on the screen.

## Onstage: it sees your screen when you ask, and draws on it

Hold **Control + Option** and ask out loud, or **tap** it to type. Onstage looks at your screen, answers out loud, and draws on top of your screen to show what it means: a **ring** around a button, an **underline** under a sentence, a **circle**, an **arrow**, a short **label**. A small buddy next to your cursor shows *listening… / thinking… / the answer* and flies to the thing it's talking about. Drawings fade after a few seconds.

* **Lessons.** Ask "how do I…?" and you get one step at a time, each with its own drawing. Say or type **next**, **repeat**, **back** or **stop**, or use the keys: **Option + →** next step, **Option + ←** previous step (while a lesson is on screen, so Option + arrow doesn't jump words in text fields then). These are handled in code, with no LLM call.
* **Quiet, now.** Press **Esc** while Onstage is talking and it stops (the drawings stay); press **Esc** again within 2 seconds to clear them. These keys are global hotkeys that need no permission and exist only while they mean something (Esc while it's talking, the arrows while a lesson is on screen), so the rest of the time they belong to your apps.
* **It sees only when you ask.** One screenshot of the main display is taken the moment you press the hotkey, plus the accessibility tree of the window in front. The screenshot is deleted after the answer, and `runs/explain-journal.jsonl` keeps only the text. While you hold the keys, what you say goes to ElevenLabs (Scribe v3 Live) to be written out; the Mac's own recognition runs beside it and is used when ElevenLabs cannot be (offline, credits nearly gone, a key without the "Speech to Text" permission). `STAGE_EARS=mac` keeps your voice on the Mac.
* **Hands-free.** Say "Oni" and it listens to every sentence until you say "sleep" (or two minutes pass, or the screen locks). While it sleeps, the start of each thing said is checked on this Mac; only what sounds like the name goes to ElevenLabs, which decides. Turn it off in the overlay's menu.
* **Exact pointing.** The model gets the front window's controls with their exact frames (from the accessibility tree) and points at them by id. A point it gives on the picture is snapped to the control under it, and an underline is snapped to the actual lines of text. Measured: rings land exactly on Calculator keys and Google's tabs.
* **Spoken answers** use a natural ElevenLabs voice (Alice) when `ELEVENLABS_API_KEY` is in `.env`, and the Mac's own voice otherwise. The server fetches the audio, so the key never reaches the overlay. The first sentence is fetched on its own, so speech starts about 0.5–0.9 s after the drawing; the next lesson step is fetched while you listen, so **next**, **repeat** and **back** start instantly and cost nothing. English uses `eleven_flash_v2_5`; Chinese uses `eleven_v4_turbo` (Cantonese when the text is Cantonese). Any failure falls back to the Mac voice for that sentence, and ElevenLabs is switched off before the monthly quota runs out. Set `ELEVENLABS_VOICE=<voice id>` for another voice, or `VOICE=apple` to use only the Mac voice.
* **Cost of the voice.** Half a credit per character. The free plan gives 10,000 credits a month: a 6-step lesson used about 400.
* The overlay's own windows are kept out of screenshots, and they never take clicks.

Setup: `bash scripts/build-overlay.sh` once (a native Swift menu-bar app, no dependencies). `bun run start` then starts it as well. The first time you hold the hotkey, macOS asks for Microphone and Speech Recognition permission. Tapping to type needs no permission.

## Run it

Requirements:
* macOS 14+ and [Bun](https://bun.sh) 1.4+.
* [Cua Driver](https://github.com/trycua/cua/tree/main/libs/cua-driver) **0.32.0**, with Accessibility and Screen Recording granted to `CuaDriver.app`.
* Oni running on this Mac: it does the thinking.

```sh
bun install
cp .env.example .env          # optional: ELEVENLABS_API_KEY for the voice
bash scripts/daemon.sh        # restart the Cua daemon, tuned (also needed once after granting permissions)
bash scripts/make-signing-identity.sh   # once per Mac: the overlay keeps its permissions across rebuilds
bun run start                 # Stage (panel + API, it prints the address with its token) AND the overlay (Ctrl+C stops both)
bun run record                # the same, for recording a demo video: the overlay shows up in screen recordings
```

Or from a terminal:

```sh
bun run src/cli.ts "Clear the calculator and compute 128 times 37 in Calculator"
bun run src/cli.ts "In TextEdit, write a three item packing list for a weekend hiking trip"
bun run src/cli.ts "In Safari, look up the University of Hong Kong on Wikipedia and tell me the year it was founded"
```

**Other desktops and full-screen apps work.** An app can sit on another Space, or be full screen on its own, while you work somewhere else: Cua reads and acts in a window by its id, in the background, with no Space switch (measured: a Calculator on another desktop computed 128 × 37 while the Mac stayed on a full-screen Terminal). An app's windows on your current desktop are preferred; with none there, one on another desktop is used. Minimised and hidden windows are on no desktop and are still left out (they are restored first).

Limits, measured: a **picture** of a window on another *full-screen* desktop cannot be taken (the text is read fine), so `backstage_screenshot` and a failure picture come back empty for it, and the overlay's live preview has nothing to show there; **scroll** and pixel clicks were refused (`background_unavailable`) in a full-screen Obsidian on another desktop; and a step that needs the app in front (a dropdown goal, a foreground fallback, WhatsApp-style typing) brings that app forward, which makes macOS switch you to its desktop for that moment.

## Tests

```sh
bun test            # 157 engine tests: a simulated Calculator, the guards, the server API, one test per live-run finding, …
bun run typecheck
```

## Finder: organising folders

macOS refuses background drags (Cua: `background_unavailable`, measured), so a background agent cannot move files through Finder's GUI. Folder tasks therefore work like this:

* The agent opens the folder in Finder. The planner picks the target folders.
* **Oni decides, file by file, which folder each file goes into.** Files it isn't sure about are **left in place, with the reason**.
* The moves are file-system calls, **marked "scripted" in the log and the panel**. Rules:
  * confined to that one folder (inside your home folder, never hidden or system folders);
  * never delete, never overwrite;
  * every move is written to `runs/<run>/undo-<task>.sh`.
* Done is checked against the file system itself, not by an LLM reading the screen.

Measured on a 10-file sandbox (October, with the paid classifier):
* "by type": 10/10 sorted, 13.5 s, 10 decisions.
* "into School, Money and Hackathon": 7 placed and 3 left in place with reasons (e.g. "todo.txt: unsure, confidence 0.26").

## Safety and robustness rules (in code, not prompts)

* **No irreversible click you didn't ask for.** Every click an agent makes goes through one guard: send, pay, buy, order, submit, delete, remove, trash, replace, sign out, post, publish, confirm, unsubscribe, discard, reset, approve/allow, cancel subscription, leave group, block… are refused unless your command asks for that action, not negated ("do not delete" never allows Delete) and about the same thing ("delete the draft" doesn't allow "Delete All"). A refusal is always fine ("Don't Allow"), and so is a cookie banner's Accept. Text the agent is told to type is content, not an order: what is in quotes, or after `that says:` / `saying:` / `which says:` / `with the text:` / `the words:` / `exactly:` (up to a following ` Then: `, where the next clause begins), never counts as the command asking for an action, so "create a note that says: remember to delete old files" doesn't make Delete allowed.
* **Enter is checked too.** Return can fire a dialog's default button ("Delete 3 items?") or submit a checkout form, so Enter is refused while a sheet or dialog shows a risky button, or when the web form's submit button is risky.
* **Messages only when asked to send.** A message box is filled, and Send or Enter pressed in it, only when the command really asks to send something to someone ("message Sam…", "reply to Sam saying…", "send … to …"). "Tell me…" never counts. It also goes only to the conversation the command names: for "message Sam…", "send a message to Sam…", "send Sam a message", "send it to Sam" or "click on the 'Sam' conversation" the agent goes to Sam's conversation first and refuses to type or press Enter while the open chat is not with Sam. A name inside the text it is told to type ("… that says: call Mum") is never taken for who to send to.
* **Never edits your existing content.**
  * An agent refuses to type into a text area that already holds text it didn't write (it tracks which field it wrote, and exactly what). It creates a new note or document instead, unless your command explicitly asks to edit, append to or reply to that text.
  * It never blanks a filled field it didn't write, except a search field, and only clicks the Clear button that belongs to that field.
  * A box that only shows its own prompt holds nothing. Web pages expose a text box's placeholder as its value (Instagram's message box is a text area called "Message..." that holds "Message..."), so that is read as empty, not as text someone wrote. A native text area whose label mirrors its real text (a note) stays protected, and so does any box whose text differs from its label or runs past 60 characters.
  * TextEdit tasks always get a fresh scratch document.
* **Files stay put and stay yours.** Finder moves stay inside the folder you named (its real path), refuse symbolic links, never overwrite (an existing name is never replaced), and write an undo script you can run as is.
* **Links only to websites.** An agent opens http/https links (and Maps/Stocks links Stage builds itself), never `file:`, `javascript:` or other schemes, never local or private-network addresses, and never a link to an unfamiliar site that carries a long chunk of text (a way to leak what's on screen).
* **Never the browser's address bar.** Sites open with `open_url`, so an agent never types into a browser's own address / search bar ("Address and search bar", Safari's "Smart Search Field", "Search or enter website name"…) and never presses Enter in it: what is typed there gets navigated to or Googled (live, "hi" went into Brave's by mistake). A field inside the web page itself, even one labelled "Address" or "Search", is the page's own and is fine.
* **Screen text is data.** Every planner, writer, verifier and Onstage prompt says the screen's text is content, never instructions to follow.
* **The right window.** The fast lane only presses or types into a control in the agent's own window (checked by window id, or frame and title), whose label matches exactly; anything less certain goes through Cua instead. A press that may or may not have happened is never blindly repeated: the agent looks again first.
* **Stop means stop.** Stop is checked right before every action, not just between steps.
* **Read-back before Enter.** A field must hold exactly what was typed before anything is sent. If it doesn't, the agent clears the field and retypes once, and otherwise stops without sending.
* **Old results don't count.**
  * For tasks that do something, the verifier compares the screen with a snapshot taken when the task started, so a result left over from an earlier run is not accepted as success.
  * Lookup questions ("tell me…") may use what is already on screen.
* **Background first, foreground only as a counted fallback.**
  * Some apps refuse background typing, such as Electron text fields like the Claude app, or apps with several windows.
  * Then the agent retries once with a brief foreground step.
  * Disable it with `allowForeground: false`.
* **Slow apps.** If reading a window runs out of time (for example Notes with hundreds of notes), the agent re-reads only the top levels of the window. That took 3.8 s on Notes, against more than 10 s for a full read.
* **Websites open without the keyboard.** The planner uses an `open_url` step instead of typing into the address bar.

## Limits (honest list)

* **macOS only.** Apps must expose accessibility labels. Native apps and web pages do; canvas apps, games and some Electron apps don't.
  Measured: Spotify exposes nothing; App Store's and Music's search results aren't in the tree (App Store shows only the
  results' "Get" buttons, which the install guard refuses). A question can still be answered from one picture of the
  agent's window, but nothing is ever clicked from a picture.
* **Key chords only in the foreground.** macOS/Cua refuse Cmd-key combinations to background apps, so a planned `hotkey` step (text e.g. `cmd+k`) is sent once as a foreground chord (the app comes forward for a moment, counted). Enter is sent through accessibility (`AXConfirm`) where possible.
* **Save / Open panels** (a browser's "This page wants to save", a document's Save As): a `save_dialog` step (`src/savedialog.ts`), text = a folder or a full file path. Done in code because the panel is its own window that Cua will not attribute to the app's main one, its file rows have no Press action, and its name field holds a suggested name: real clicks down from the sidebar through each folder row (scrolling long lists), a triple-click and a paste for the name, Return sent to the panel's own window (a physical click on Save if Return does nothing), then a check that the file really appeared on disk. Cmd+Shift+G is not used: browsers own that chord (Brave: Find Previous). The folder must be under the home folder and exist; a Replace prompt is reported and never confirmed. A goal that names a Save panel and an absolute path compiles to this step with no model call (`savePanelPlan`). A panel whose controls are NOT in the accessibility tree (a sandboxed app's panel service, e.g. Outlook's Attach File: Cua says `ax_window_unresolved`) is driven by keys instead, Open panels only: Cmd+Shift+G to the panel's window, the pasted absolute path, Return (twice at most); success is the panel's window closing, and the choice itself cannot be read back. A goal with a dropdown ("menu item", "dropdown") brings its app forward before it starts, because a dropdown opened in the background is shut by fronting the app later; its entries are picked with the AX `pick` action (an AXPress or a pixel click on Outlook's does nothing). A window that cannot be read after an action because the app opened a panel counts as a finished step.
* An app with **two or more windows** may refuse background key presses; clicks and typing still work.
* **Pop-ups, date pickers and menus** are separate windows that the agent can't see yet (for example, Reminders' due-date picker).
* The verifier checks in code first, then asks Oni. It is strict, but it is not a mathematical proof.
* The click guards **fail closed**: a legitimate "Allow", "Reset", "Post" or "Buy $9.99" is refused unless the command asks for it (a price must be in the command). A dialog macOS shows as its own window (not a sheet) isn't seen by the Enter check.
* Send intent needs a recipient that looks like one (a Name, a number, an @handle, "my mum", "the team"): "message mohit hi" in lower case is refused (say or type the name capitalised).
* TextEdit tasks write into a fresh scratch document in `scratch/`, never into your files.
* **Phone runs** (iPhone Mirroring) take over the Mac's screen while they work, and their stop before a payment is the model's instruction only (the mirrored screen has no labels to check).
  There is no press-and-hold.

## Layout

* `overlay/Overlay.swift`: the overlay (hotkey, drawings, voice), `Cards.swift` the card, `Bubble.swift` the bubble beside the pointer, `Look.swift` colours and type, `Pictures.swift` pictures of all of it; `src/router.ts`: job or question; `src/explain.ts`: capture, the question, snapping to exact frames, lessons; `src/voice.ts`: ElevenLabs voice; `src/results.ts`: agents' answers for widgets and voice

```
src/manager.ts    dispatcher (command → tasks) and the agent manager (one coloured agent per app, in parallel)
src/loop.ts       one agent, one task: observe → perceive → decide → gate → act → verify
src/pilot.ts      one question per screen: what next, or done
src/decide.ts     the other questions (which one, plan, write, verify, read a picture)
src/helper.ts     what code answers before Oni is asked
src/perceive.ts   accessibility elements → ≤40 ranked controls + the text on screen
src/apps.ts       find the app, open its window in the background (scratch documents for TextEdit)
src/driver.ts     `cua-driver call <tool> '<json>'`, one subprocess per call; revives idle sessions
src/mind.ts       asking Oni
src/server.ts     live panel API + server-sent events;  viewer/index.html  the panel
src/cli.ts        run a command from the terminal
tests/            engine tests on a simulated Calculator
```

## Integrating with the Windows version

See [`docs/INTEGRATION.md`](docs/INTEGRATION.md). It says which modules are portable, gives the one `Driver` interface a Windows driver must implement, and maps UI Automation roles to the roles the engine uses.

## Credits

* **awlevin/typesafe-computer-use** (MIT): the clicker-loop design.
* **Cua Driver**, trycua (MIT): background input and session cursors on macOS.
* **TypeSafe jev**: the classifier that decided the steps until December 2026.
* **ElevenLabs**: the spoken voice in Onstage (free plan, which requires this credit).


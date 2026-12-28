# Oni

Oni is a personal AI assistant that runs on your own Mac. You type or talk in one place. It remembers in plain Markdown
notes, works in your apps, mail and calendar, and asks before it sends an email.

It thinks with Claude, through the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/python), on an ordinary
Claude subscription. When Claude is at its limit, Codex takes over in the middle of the message.

<a href="https://github.com/Mohit-pjcts/oni/releases/download/film/oni-film.mp4"><img src="docs/img/film.webp" width="880" alt="Scenes from the film: one lit window in the dark, a city lighting up, the number 4 in the chat joined by a line to the number 4 on a building, a new building going up, and light sweeping over the city."></a>

**[Watch the film](https://github.com/Mohit-pjcts/oni/releases/download/film/oni-film.mp4)** (2:10, with sound; also in
[1080p](https://github.com/Mohit-pjcts/oni/releases/download/film/oni-film-1080p.mp4)). Most AI is a black box. Oni has windows: its notes and tools
are a city, and the number on a step in the chat is the number on the building it went to.

<sub>The dashboard in the film is the real one with invented data. The black tower, the rising building and the note card are drawn for it.</sub>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/asks-dark.png">
  <img src="docs/img/asks-light.png" alt="Oni's dashboard: the notes as a city on the left, the conversation on the right. Oni has searched the notes, looked up a contact, and now waits for a click before it sends an email.">
</picture>

<sub>The dashboard with invented data. Every building is a note, every district an area of life, and the towers downtown are
Oni's tools. The numbers are what Oni did for this message.</sub>

One person built it for one Mac, and it is still changing. [Status](#status) says what works and what does not.

## What is unusual about it

- **Email asks for a click.** Chat messages, Stage, apps and commands run without one. Reading untrusted text
  suspends standing email permissions. Programs opened through apps can escape the shell sandbox.
  [How the checks work](docs/adr/0013-email-approvals.md)
- Stage can list chats, read a conversation and send a message on request. It does not monitor your inbox.

- **There are no chats to pick from.** Oni files each message under a *Space* (a course, a project, a trip) and learns from your
  corrections. Each Space keeps a short context and a log of where the work stands.
  [ADR 0011](docs/adr/0011-spaces-replace-threads.md)
- **The model can be swapped in the middle of a message.** Oni owns the conversation, the tools and the rules. Codex gets the same
  ones, and is told what Claude had already done, so that it does not send anything twice.
  [ADR 0007](docs/adr/0007-engine-seam-oni-tools-and-oni-owned-transcript.md)
- **It runs on subscriptions.** Claude and ChatGPT plans, no price per token. API keys are removed from the engine's
  environment, because one would switch the billing. [ADR 0006](docs/adr/0006-agent-sdk-on-subscription-replaces-langgraph.md)
- **It learns a job by doing it once.** What worked is kept as a skill, with its script, and corrected when it stops working. "Learn how to ..."
  works too.
- **Memory is a folder of notes.** No hidden database of facts. You can read, edit and undo everything Oni learned.

## How it fits together

```mermaid
flowchart TB
    you["Dashboard · voice · terminal · iPhone Shortcut"]

    subgraph server["oni-server"]
        stream["Stream<br/>picks the Space, queues, keeps the transcript"]
        engine["Engine<br/>Claude, or Codex when Claude is out"]
        gate{"Gate<br/>allow, ask or refuse"}
    end

    researcher["Researcher<br/>web search and fetch, nothing else"]
    shell["Shell commands<br/>inside a macOS sandbox"]

    subgraph tools["oni-tools, an MCP server"]
        direction LR
        notes["Notes"]
        mac["Mac apps"]
        mail["Mail and calendar"]
        more["Codex, ElevenLabs,<br/>RunPod, Stage"]
    end

    you -->|message| stream --> engine
    engine -->|every tool call| gate
    gate -->|asks you first| you
    gate --> tools
    gate --> shell
    engine -->|question| researcher
    researcher -->|summary with sources| engine
```

Both servers listen on this Mac only, unless you give one your Tailscale address for iPhone Shortcuts. The tools live in a
server of their own, so that both engines and a plain Claude Code session in the terminal (`oni launch`) use the same ones.
[Stage](stage/README.md) is the program that drives apps on the screen. It runs on its own, written in TypeScript and Swift.

## See it without any account

This runs the real backend with invented data and a scripted engine. It needs [uv](https://docs.astral.sh/uv/) and
Node 24 or newer. It calls no model, and the process seals itself off from the internet.

```bash
git clone https://github.com/Mohit-pjcts/oni.git
cd oni
uv sync
(cd dashboard && npm ci && npm run build:served)
uv run python scripts/demo_stack.py
```

Open <http://127.0.0.1:8890>. Type `email Ines yes to the flat` to see it ask, or `look up tide tables` to see how it handles an outside source.
Stop it with Ctrl-C; its data goes with it.

## Run it for real

You need a Mac, [Claude Code](https://code.claude.com/docs/en/overview) signed in with a Claude plan, and the four setup lines
above.

```bash
claude auth status             # must say "authMethod": "claude.ai"
uv sync --extra semantic       # optional: search notes by meaning, not only by words (a large download)
cp .env.example .env           # works as it is; it says where notes and data go
```

Then start the two servers, each in its own terminal:

```bash
uv run oni-tools
uv run oni-server
```

Open <http://127.0.0.1:8765>, or run `uv run oni chat`. Try "Remember that my favourite tea is oolong", and look in
`~/Documents/OniVault`.

Everything else is optional and off until its key or login is there: Codex, Gmail and Google Calendar, ElevenLabs, RunPod,
Stage. macOS asks for permission the first time Oni uses an app. The [guide](docs/ONI-GUIDE.md#16-configuration) lists every
setting.

**Before you point it at your own data**, read [what the sandbox does not stop](SECURITY.md#what-the-sandbox-does-not-stop).

## Work on it

```bash
uv sync --extra dev
uv run pytest -q               # fakes only: no model, no network, no cost
uv run ruff check
uv run mypy
cd dashboard
npx tsc --noEmit
npm run lint
npm test
npm run test:browser           # the main flows in Chrome, on the demo
```

CI runs the same on every push. A second kind of test, `evals/agent`, gives the real model whole tasks in a sealed copy with
invented data. It uses up part of your plan.

| Folder | Holds |
|---|---|
| [`src/oni`](src/oni) | the backend: servers, engines, gate, router, tools, note search |
| [`dashboard`](dashboard) | the React dashboard, with [its own README](dashboard/README.md) |
| [`docs`](docs/README.md) | the guide, decisions, what was verified, the working log |
| [`tests`](tests), [`evals`](evals) | tests with fakes, and measurements with the real model |
| [`scripts`](scripts) | the demo, live checks, setup |

## Status

Version 0.1.0, in development. The parts used every day are the conversation, the notes, Spaces, approvals and scheduled tasks.
"Checked live" below means tried with the real model and a running backend, not only with tests.

- **Checked live:** answers on both engines, notes, approvals, taint, the researcher, the sandbox, scheduled jobs, voice with a
  simulated microphone, Codex images and reviews. Sending is always tested with stand-ins.
- **Never tried for real:** a true Claude limit (the switch to Codex was tried with a simulated one), Gmail and Google
  Calendar in this version, starting a paid RunPod machine, a human voice in Talk, the dashboard in Safari or on a real phone.
- **Weak spots:** the first words of a new conversation take about 4 seconds, later ones 1 to 3. For short keyword searches the
  right note is among the first ten 98% of the time, but first only 38% of the time.
- **Not there:** an iPhone app, Linux or Windows support, more than one user. Times are fixed to Hong Kong.
- **Not settled:** whether a Claude plan may power a personal app like this one. ADR 0006 has the details.

[docs/VERIFICATION.md](docs/VERIFICATION.md) has the evidence for each part.

## Rights

There is no licence. All rights are reserved: you may read the code here, but not reuse it without permission.

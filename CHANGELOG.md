# Changelog

Versions follow [Semantic Versioning](https://semver.org). Until 1.0, anything may change between versions.

## 0.1.0 (in development, not yet tagged)

The first version of the rewrite. [Version 1](https://github.com/Mohit-pjcts/assistant) ran on LangGraph and paid per token.

### 2026-12-23

- Chat and desktop work can proceed after outside reads. Email, guest notifications and final payment still ask.
- Added model-free Stage chat tools.
- Added support for an organized vault layout. Existing vaults stay in place.
- Search also reads the names and the one-line summary of a note. An hourly keeper files misplaced notes and reports problems.
- Instagram chats can be opened by exact `@handle`.
- The last known Claude usage survives a restart.

### What it has

- One conversation for the dashboard, voice, the terminal and the phone, filed by Space, with a router that learns from corrections.
- Notes as the only long-term memory, with local search, and a log of everything Oni wrote.
- Claude on a subscription, and Codex as a full second engine when Claude is at its limit or signed out.
- One gate for both engines: a quarantined web researcher, taint, approvals, and a macOS sandbox around every shell command.
- Tools for Mac apps, mail and calendars, a board, images, sound, GPU work and screen control, in one server.
- Scheduled tasks, automations, a daily brief and calendar alerts. They report failures, and nothing is repeated after a restart.
- The Atlas: a dashboard with a map of the notes, light and dark, keyboard and phone layouts, and a demo with invented data.

### Known problems

- Gmail and Google Calendar need a new sign-in.
- An older server cannot open data that a newer one has used. Restart both servers together.
- [What was never tried](docs/VERIFICATION.md).

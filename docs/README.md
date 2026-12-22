# Documentation

Start with the [README](../README.md) for what Oni is and how to run it.

| Read | When you want |
|---|---|
| [ONI-GUIDE.md](ONI-GUIDE.md) | the whole of Oni, part by part: a message's life, Spaces, memory, safety, tools, settings, recipes |
| [VERIFICATION.md](VERIFICATION.md) | what was checked with the real thing, how, and what was never tried |
| [../SECURITY.md](../SECURITY.md) | the threat model and what the sandbox does not stop |
| [../CONTEXT.md](../CONTEXT.md) | what the project's words mean |
| [../dashboard/README.md](../dashboard/README.md) | the dashboard's design system and code |
| [../CHANGELOG.md](../CHANGELOG.md) | what changed between versions |

## Decisions

Each records one choice that is hard to reverse, and why it was made. Numbers 0001 to 0005 belong to
[v1](https://github.com/Mohit-pjcts/assistant).

- [0006](adr/0006-agent-sdk-on-subscription-replaces-langgraph.md): the Claude Agent SDK on a subscription replaces LangGraph
- [0007](adr/0007-engine-seam-oni-tools-and-oni-owned-transcript.md): one tool server, and a transcript that Oni owns
- [0008](adr/0008-max-capability-with-taint-gate-and-quarantine.md): full capability, with a taint gate and a quarantine reader
- [0009](adr/0009-runpod-never-asks-with-a-hard-monthly-cap.md): RunPod never asks, and has a hard monthly cap
- [0010](adr/0010-phone-first-fallback-keeps-an-api-billed-on-device-oni.md): the phone falls back to v1's Oni on the device
- [0011](adr/0011-spaces-replace-threads.md): Spaces replace threads
- [0012](adr/0012-macos-holds-every-shell-command.md): macOS holds every shell command

## Working papers

These were written along the way and are kept as they were. Where they differ from the guide, the guide is right.

- [STEPS.md](STEPS.md): the working log, one entry for each piece of work, with the reasons
- [PLAN.md](PLAN.md): the plan that started version 2
- [plans/spaces.md](plans/spaces.md): the plan for Spaces
- [plans/better-oni.md](plans/better-oni.md): measurements and the plan for reliability, speed and the new dashboard
- [plans/going-public.md](plans/going-public.md): what it would take to make this repository public

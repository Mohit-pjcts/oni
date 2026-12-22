# Security

Oni can read your files, run commands, and act in your apps. This page says what it defends against, how, and where that ends.
It is a personal project: nobody outside it has audited it.

## Threat model

**The main threat is text written by somebody else.** A web page, an email or a message can contain instructions meant for the
model. Oni assumes that the model may follow them, so the defence is in code, at the point where something would happen.

1. **Quarantine.** The main agent has no web access. A researcher with only web search and fetch reads pages and returns a summary.
2. **Taint.** When untrusted text still reaches the main agent, the session is marked. Until that is cleared, shell commands, paid
   work, deleting notes and writing outside Oni's own folders wait for a click.
3. **Always ask.** Emails and iMessages that Oni sends for you, and changes to a Google calendar, wait for a click every time. The exceptions are an automation that you set up yourself for exact recipients, and
   notices to your own phone.
4. **A sandbox around the shell.** macOS keeps every shell command away from Oni's keys, its records, its own servers (so it
   cannot press Approve), your login items, and other apps.
5. **Hard limits.** RunPod has a monthly cap that is checked before anything is started, and refuses when it cannot check.

**Also covered:** a web page open in your browser cannot use Oni's API, and pages with full tool output answer only to this Mac.

**Not covered:** somebody who already has your Mac account, other programs that run as you outside the sandbox, and the
providers themselves, who see what is sent to them. There is no login. If you let Oni listen on a private network for a
phone, every device there can use the endpoints that are not limited to this Mac. Never expose it to the internet.

## What the sandbox does not stop

- **The network is open.** A command can send what it can read to any other address. The gate asks first only in a tainted session.
- **Most of your files can be read**, browser profiles included, and Messages and Mail if Oni has Full Disk Access.
- **Programs outside it that take orders**, such as Docker, `tmux` or a local development server.
- **Files that something else runs later**, such as a script in a project that you start yourself.
- **Made-up clicks and key presses**, if macOS gave Oni the Accessibility right.
- **A command you approve** that names `osascript`, `open` or `shortcuts` acts with your rights. Read the whole card.
- **Codex as a coding tool** (`codex_run`) uses Codex's own sandbox. Without write access it can still read files, Oni's keys
  included.
- **Text on the screen.** What Oni reads through Stage does not taint a session. That was a deliberate choice, for fewer
  questions.

`sandbox-exec` is marked as deprecated by Apple. If it is missing, Oni runs no shell command at all.
[The guide, section 7](docs/ONI-GUIDE.md#7-safety-quarantine-taint-gates) has the details, and
[ADR 0012](docs/adr/0012-macos-holds-every-shell-command.md) the reasons.

## Reporting a problem

Please do not open a public issue for a security problem. Use **Report a vulnerability** on the repository's Security tab if it is
there. If it is not, open an issue that only asks for a private contact, without details.

Only the newest version on `main` is looked after. One person does this in their free time, so there is no promised answer time.

"""The macOS sandbox every shell command runs in, on both engines.

A shell has endless ways to spell a command, so the gate cannot tell from the text what one will do. macOS can: a process
started by ``sandbox-exec`` keeps its limits, and so does everything it starts, also after it has detached itself. The
profile allows everything except what would get around Mohit's click:

- Oni's own ports, where the approvals and the ungated tool server answer;
- writing or reading what :mod:`oni.protected` lists;
- controlling other apps (Apple events, ``open``, Shortcuts, the accessibility interface): they act as Mohit, outside this
  sandbox. A command that names such a program is a card, and an approved one gets the looser profile, once.

Codex's commands are started here (:func:`command`). Claude Code starts its own, through the program that
``CLAUDE_CODE_SHELL_PREFIX`` names (:func:`install`); the model never sees it. An approved command carries a random number
that only Oni knows and that works once (:func:`grant`).

What it cannot stop is listed in docs/ONI-GUIDE.md, section 7. macOS allows no sandbox inside a sandbox, so programs that
bring their own need it switched off (see :data:`HINT`).
"""

from __future__ import annotations

import os
import re
import secrets
import shlex
import time
from contextlib import suppress
from pathlib import Path

from oni.config import get_settings
from oni.protected import SHELL_DIR, places, real

SANDBOX = "/usr/bin/sandbox-exec"
SHELL = "/bin/zsh"
DEV_PORT = 5173  # the dashboard's dev server: a page from there may talk to Oni, so nobody may pretend to be it
MAC_PROGRAMS = ("/usr/bin/osascript", "/usr/bin/open", "/usr/bin/shortcuts", "/usr/bin/automator", "/usr/bin/osacompile")
SHORTCUTS_SERVICES = ("com.apple.siriactionsd.xpc", "com.apple.siri.VoiceShortcuts.xpc", "com.apple.shortcuts.systemshortcutservice.runner")
# These only look, but macOS starts no program with owner rights (setuid) inside a sandbox, so they run outside it.
LOOK_ONLY = ("/bin/ps", "/usr/bin/top")
GRANT_S = 3600  # an approved command starts at once; a number left over after this is swept up

HINT = ("[Oni's shell commands run inside a macOS sandbox. It keeps them away from Oni's own servers, records, code, keys and "
        "Trusted Sources, and from controlling other apps. Do not look for a way around it. If this needs osascript, open or "
        "shortcuts, write that program in the command itself and Mohit is asked. A program with a sandbox of its own needs it off: "
        "Chrome --no-sandbox, swift build --disable-sandbox.]")
_BLOCKED = re.compile(r"operation not permitted|not allowed to send apple events|\(-600\)|sandbox_apply|sandbox initialization failed|"
                      r"communicate with a helper application|failed to initialize sandbox", re.IGNORECASE)


def missing() -> str | None:
    """Why no shell command may run on this Mac, or None. Without the sandbox nothing holds them, so they do not run."""
    if os.access(SANDBOX, os.X_OK):
        return None
    return f"Shell commands are switched off: this system has no {SANDBOX}, and without it nothing would keep them in bounds."


def _quoted(path: Path | str) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(mac: bool = False) -> str:
    """The rules in Apple's profile language; a later rule wins. ``mac``: Mohit approved controlling other apps."""
    settings, known = get_settings(), places()
    ports = (settings.server_port, settings.tools_port)
    protected = (*known.sealed, *known.secret, *known.asks)

    def under(paths: tuple[Path, ...]) -> str:
        return " ".join(f"(subpath {_quoted(p)})" for p in paths)

    # Moving a folder above a protected file away, changing the file there and moving it back would get past its path.
    above = dict.fromkeys(parent for path in (*protected, *known.free) for parent in path.parents)
    rules = [
        "(version 1)", "(allow default)",
        "(deny network-outbound " + " ".join(f'(remote ip "*:{p}")' for p in ports) + ' (remote ip "localhost:22"))',
        "(deny network-bind " + " ".join(f'(local ip "*:{p}")' for p in (*ports, DEV_PORT)) + ")",
        f"(deny file-write* file-link {under(protected)})",
        "(deny file-write-unlink " + " ".join(f"(literal {_quoted(p)})" for p in above) + ")",
        *([f"(allow file-write* {under(known.free)})"] if known.free else []),
        *(f"(deny file-write-unlink (literal {_quoted(p)}))" for p in known.free),
        f"(deny file-read* {under(known.secret)})",
        "(deny job-creation)", "(deny mach-priv-task-port)",
        "(allow process-exec* (with no-sandbox) " + " ".join(f"(literal {_quoted(p)})" for p in LOOK_ONLY) + ")",
    ]
    if not mac:
        rules += [
            "(deny appleevent-send)", "(deny lsopen)",
            '(deny mach-lookup (local-name "com.apple.axserver") ' + " ".join(f'(global-name "{n}")' for n in SHORTCUTS_SERVICES) + ")",
            "(deny process-exec " + " ".join(f"(literal {_quoted(p)})" for p in MAC_PROGRAMS) + ")",
        ]
    return "\n".join(rules) + "\n"


def _folder() -> Path:
    folder = real(get_settings().data_dir) / SHELL_DIR
    (folder / "grants").mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


def _save(path: Path, text: str, mode: int = 0o600) -> Path:
    """Replace the file in one step, and only when it changes: a command may be starting right now."""
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        fresh = path.with_name(f"{path.name}.{os.getpid()}.new")
        fresh.write_text(text, encoding="utf-8")
        fresh.chmod(mode)
        fresh.replace(path)
    return path


def _profile_file(mac: bool) -> Path:
    return _save(_folder() / ("mac.sb" if mac else "shell.sb"), profile(mac))


def install(name: str = "run", hooks: tuple[str, ...] = ()) -> str:
    """Write the profiles as they must be now, and the program Claude Code starts its shell commands with.

    ``hooks``: Claude Code starts its hook commands the same way, and Oni's own must write its records. They are let through
    word for word; a command of the model's never arrives like that, because Claude Code adds its own lines around it."""
    strict, loose, grants = _profile_file(False), _profile_file(True), _folder() / "grants"
    for old in grants.iterdir():
        with suppress(OSError):
            if time.time() - old.stat().st_mtime > GRANT_S:
                old.unlink()
    through = "".join(f'[ "$*" = {shlex.quote(hook)} ] && exec /bin/sh -c "$*"\n' for hook in hooks)
    return str(_save(_folder() / name, f"""#!/bin/sh
# Written by Oni (oni.engine.sandbox): every shell command Claude Code starts comes through here.
{through}profile={shlex.quote(str(strict))}
grant=$(printf '%s\\n' "$*" | /usr/bin/sed -n 's/.*oni-grant-\\([0-9a-f]\\{{32\\}}\\).*/\\1/p' | /usr/bin/head -1)
if [ -n "$grant" ] && /bin/rm {shlex.quote(str(grants))}/"$grant" 2>/dev/null; then profile={shlex.quote(str(loose))}; fi
exec {SANDBOX} -f "$profile" {SHELL} -c "$*"
""", 0o700))


def grant(command: str) -> str:
    """The approved command with a number that lets it, once, control other apps."""
    number = secrets.token_hex(16)
    (_folder() / "grants" / number).touch(mode=0o600)
    return f": oni-grant-{number}\n{command}"


def program(command: list[str], mac: bool = False) -> list[str]:
    """This command line, inside the sandbox."""
    return [SANDBOX, "-f", str(_profile_file(mac)), *command]


def command(script: str, mac: bool = False) -> list[str]:
    """What runs this script inside the sandbox."""
    return program([SHELL, "-lc", script], mac)


def hint(output: str) -> str | None:
    """What to tell the model when the sandbox seems to have stopped its command."""
    return HINT if _BLOCKED.search(output) else None

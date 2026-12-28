"""The macOS sandbox every shell command runs in, on both engines.

A shell has endless ways to spell a command, so the gate cannot tell from the text what one will do. macOS can: a process
started by ``sandbox-exec`` keeps its limits, and so does everything it starts, also after it has detached itself. The
profile allows everything except what would get around Mohit's click:

- Oni's own ports, where the approvals and the ungated tool server answer;
- writing or reading what :mod:`oni.protected` lists;
Apps and launch jobs are permitted. A program launched through another app can run outside this sandbox;
the protection guards against mistakes and simple tricks.

Codex's commands are started here (:func:`command`). Claude Code starts its own, through the program that
``CLAUDE_CODE_SHELL_PREFIX`` names (:func:`install`); the model never sees it.

What it cannot stop is listed in docs/ONI-GUIDE.md, section 7. macOS allows no sandbox inside a sandbox, so programs that
bring their own need it switched off (see :data:`HINT`).
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

from oni.config import get_settings
from oni.protected import SHELL_DIR, places, real

SANDBOX = "/usr/bin/sandbox-exec"
SHELL = "/bin/zsh"
DEV_PORT = 5173  # the dashboard's dev server: a page from there may talk to Oni, so nobody may pretend to be it
# These only look, but macOS starts no program with owner rights (setuid) inside a sandbox, so they run outside it.
LOOK_ONLY = ("/bin/ps", "/usr/bin/top")

HINT = ("[Oni's shell commands run inside a macOS sandbox. It keeps them away from Oni's own servers, records, code, keys and "
        "Trusted Sources. Apps, Stage and launch jobs are allowed. Do not look for a way around its protections. "
        "AppleScript to an app never works here (macOS refuses it from any sandbox): use the oni tools for windows, tabs, videos, music, notes and "
        "reminders, or `backstage` for the rest, and do not hand the job to Mohit. A program with a sandbox of its own needs it off: Chrome --no-sandbox, swift build --disable-sandbox.]")
_BLOCKED = re.compile(r"operation not permitted|not allowed to send apple events|\(-600\)|\(-10004\)|sandbox_apply|sandbox initialization failed|"
                      r"communicate with a helper application|failed to initialize sandbox", re.IGNORECASE)


def missing() -> str | None:
    """Why no shell command may run on this Mac, or None. Without the sandbox nothing holds them, so they do not run."""
    if os.access(SANDBOX, os.X_OK):
        return None
    return f"Shell commands are switched off: this system has no {SANDBOX}, and without it nothing would keep them in bounds."


def _quoted(path: Path | str) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile() -> str:
    """The rules in Apple's profile language; a later rule wins."""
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
        "(deny mach-priv-task-port)",
        "(allow process-exec* (with no-sandbox) " + " ".join(f"(literal {_quoted(p)})" for p in LOOK_ONLY) + ")",
    ]
    return "\n".join(rules) + "\n"


def _folder() -> Path:
    folder = real(get_settings().data_dir) / SHELL_DIR
    folder.mkdir(parents=True, exist_ok=True)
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


def _profile_file() -> Path:
    return _save(_folder() / "shell.sb", profile())


def install(name: str = "run", hooks: tuple[str, ...] = ()) -> str:
    """Write the sandbox and Claude Code's shell wrapper.

    Oni's own hook commands are let through word for word so they can write its records.
    """
    profile_path = _profile_file()
    through = "".join(f'[ "$*" = {shlex.quote(hook)} ] && exec /bin/sh -c "$*"\n' for hook in hooks)
    return str(_save(_folder() / name, f"""#!/bin/sh
# Written by Oni (oni.engine.sandbox): every shell command Claude Code starts comes through here.
{through}exec {SANDBOX} -f {shlex.quote(str(profile_path))} {SHELL} -c "$*"
""", 0o700))


def program(command: list[str]) -> list[str]:
    """This command line, inside the sandbox."""
    return [SANDBOX, "-f", str(_profile_file()), *command]


def command(script: str) -> list[str]:
    """What runs this script inside the sandbox."""
    return program([SHELL, "-lc", script])


def hint(output: str) -> str | None:
    """What to tell the model when the sandbox seems to have stopped its command."""
    return HINT if _BLOCKED.search(output) else None

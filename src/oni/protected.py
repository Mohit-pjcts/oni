"""The places a model's tool call must not reach, whichever engine and whichever tool.

Oni's databases hold the taint, the approvals and the standing pre-approvals, so whoever can write them can click Approve.
Three rules follow. Two callers apply them: the gate looks at the path of a file tool (:func:`writing`, :func:`reading`),
and macOS holds every shell command to the same list (:mod:`oni.engine.sandbox`), because no reading of a command's text
can.

- **sealed**: nobody writes here but Oni's own code. Its data folder, without the scratch folder and what Spaces keep there.
- **secret**: nobody reads or writes here either. The keys and logins that Oni's own tools use behind their gates.
- **asks**: a change needs Mohit's click, and a shell command cannot make it: Trusted Sources, the code Oni runs from, and
  Oni's skills, which have a tool of their own (:mod:`oni.tools.skill_tools`).

Between these, ``own-code`` in the data folder holds the copies in which Oni changes its own code (:mod:`oni.own_code`): the
file tools may write there, a shell may not, and what becomes of such a copy is decided when it is to go live.
"""

from __future__ import annotations

import os
import sys
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from oni.config import dotenv_file, get_settings
from oni.skills import folder as skills_folder
from oni.spaces import TRUSTED_NOTE

# Extra folders that count like scratch: every Space's ``<files>/Oni/`` output folder. Set by the server
# from the Space registry; Oni's own output folder is never a place untrusted content can do harm.
OUTPUT_DIRS: list[Path] = []

SHELL_DIR = "shell"  # in the data folder: the sandbox's own files
OWN_CODE = "own-code"  # in the data folder: copies of Oni's code that it is changing


@dataclass(frozen=True)
class Places:
    """Absolute paths with links followed. A folder stands for everything below it."""

    sealed: tuple[Path, ...]
    free: tuple[Path, ...]  # folders inside a sealed one where work is welcome
    secret: tuple[Path, ...]
    asks: tuple[Path, ...]


def real(path: str | Path, cwd: str | Path | None = None) -> Path:
    """The file a path leads to: absolute, links followed, without macOS's second name for the data volume."""
    found = os.path.realpath(os.path.join(cwd or os.getcwd(), os.path.expanduser(path)))
    return Path(found.removeprefix("/System/Volumes/Data") or "/")


def _key(path: Path) -> tuple[str, ...]:
    """What two spellings of one path share: the disk ignores case and how an accent is encoded."""
    return Path(unicodedata.normalize("NFC", str(path)).casefold()).parts


def below(path: Path, roots: Iterable[Path]) -> bool:
    """Is this path one of these, or inside one?"""
    key = _key(path)
    return any(key[: len(root)] == root for root in map(_key, roots))


def places() -> Places:
    settings, home = get_settings(), Path.home()
    data = real(settings.data_dir)
    # Compared before and after following links: a scratch folder turned into a link must not open what it leads to.
    inside = [data / "scratch", *(real(p) for p in OUTPUT_DIRS)]
    free = [p for p in inside if real(p) == p and below(p, [data]) and p != data and not below(p, [data / SHELL_DIR])]
    logins = [os.environ.get(name, "").strip() for name in (
        "GOOGLE_CALENDAR_MCP_CREDENTIALS", "GOOGLE_CALENDAR_MCP_TOKEN_PATH", "GMAIL_OAUTH_PATH", "GMAIL_CREDENTIALS_PATH")]
    secret: list[str | Path] = [dotenv_file(), home / ".gmail-mcp", home / ".config/google-calendar-mcp", data / SHELL_DIR, *filter(None, logins)]
    asks = [settings.vault_dir / TRUSTED_NOTE, Path(__file__).parent, skills_folder(settings.vault_dir)]
    if sys.prefix != sys.base_prefix:
        asks.append(Path(sys.prefix))
    return Places((data,), tuple(free), tuple(map(real, secret)), tuple(map(real, asks)))


def _twin(path: Path, roots: Iterable[Path]) -> bool:
    """Is it one of these files under another name (a hard link, or macOS's ``/.vol`` numbers)?"""
    try:
        found = path.stat()
    except (OSError, ValueError):
        return False
    if found.st_nlink < 2 and not str(path).startswith("/.vol/"):
        return False
    for root in roots:
        try:
            files = [entry.stat() for entry in os.scandir(root)] if root.is_dir() else [root.stat()]
        except OSError:
            continue
        if any((f.st_dev, f.st_ino) == (found.st_dev, found.st_ino) for f in files):
            return True
    return False


def writing(path: str, cwd: str | None = None) -> tuple[str, str] | None:
    """The rule for changing this file: ``("deny" | "ask", why)``, or None when it is an ordinary file."""
    target, known = real(path, cwd), places()
    if below(target, known.secret) or _twin(target, known.secret):
        return "deny", f"{target} holds Oni's own keys, so no tool may touch it"
    if own_copy(target):
        return ("deny", f"{target} belongs to git") if ".git" in _key(target) else None
    if (below(target, known.sealed) and not below(target, known.free)) or _twin(target, known.sealed):
        return "deny", f"{target} is Oni's own record, which only Oni's own code writes. Use the oni tools, or save files in {known.sealed[0] / 'scratch'}"
    if below(target, [real(skills_folder(get_settings().vault_dir))]):
        return "deny", "skills are written with `save_skill`, which keeps the older text and the list in step"
    if below(target, known.asks):
        return "ask", f"{target} is part of what Oni itself runs"
    return None


def own_copy(target: Path) -> bool:
    """Is it a file in a copy of Oni's code that it is changing? Not under another name, and not the folder itself."""
    folder = real(get_settings().data_dir) / OWN_CODE
    return real(folder) == folder and below(target, [folder]) and len(_key(target)) > len(_key(folder)) + 1 and not _linked(target)


def _linked(path: Path) -> bool:
    try:
        return path.stat().st_nlink > 1
    except OSError:
        return False


def reading(path: str, cwd: str | None = None) -> str | None:
    """Why this file may not be read, or None."""
    target, known = real(path, cwd), places()
    if below(target, known.secret) or _twin(target, known.secret):
        return f"{target} holds Oni's own keys, so no tool may read it"
    return None


def holds_protected(folder: Path) -> bool:
    """Would the right to write in this folder reach a protected place, either inside it or around it?"""
    known, target = places(), real(folder)
    if below(target, known.free):
        return False
    every = (*known.sealed, *known.secret, *known.asks)
    return below(target, every) or any(below(p, [target]) for p in every)

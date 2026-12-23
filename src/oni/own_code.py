"""How Oni changes its own code: in a copy, tested, and taken back by itself when it does not come up.

``start`` makes a git worktree below the data folder. The model edits files there with its file tools; a shell cannot write
there (:mod:`oni.protected`), so every edit has passed the gate. ``finish`` runs the checks CI runs, inside the shell's
sandbox, commits, and leaves a small program behind that waits until no answer is being written, brings the commit into the
folder Oni runs from, restarts what changed and asks it whether it is well. If not, the commit is reverted and the old code
started again. Mohit hears how it ended. Nothing is pushed.

:func:`needs_mohit` names the changes that wait for a click: those to what keeps Oni in bounds, and those made while text
from outside was in the conversation, because a page must not be able to write Oni's code.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from oni.config import SECRET_NAME, get_settings
from oni.notify import Outbox
from oni.protected import OWN_CODE

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CHECK_SECONDS = 300
IDLE_SECONDS = 1800  # a change waits this long for a quiet moment
WELL_SECONDS = 60  # and Oni has this long to answer after the restart
OUTSIDE = ".outside"  # beside the copy: text from outside was in a conversation that edited it

# What decides what Oni may do. A change here is Mohit's to approve, and so is one to the tests that hold it in place.
_KEEPERS = {"policy", "protected", "approvals", "trusted", "caps", "lessons", "own_code", "config", "gate", "sandbox", "shell_words",
            "claude", "codex", "builtins", "local_only", "safety", "live", "spend", "own_code_tools"}
_TOP = {"CLAUDE.md", "AGENTS.md"}
# Never through here: what is installed or run elsewhere cannot be tested or taken back by a restart.
_NOT_HERE = re.compile(r"(^|/)(pyproject\.toml|uv\.lock|package(-lock)?\.json|bun\.lockb?|\.env[^/]*|\.gitattributes|\.gitmodules)$|^\.github/|^dashboard/src-tauri/")


class ChangeError(RuntimeError):
    """Why a change cannot go on, in words for the model."""


def git(folder: Path, *args: str, check: bool = True) -> str:
    # No hooks: they would run outside every sandbox.
    done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false", *args], cwd=folder,
                          capture_output=True, text=True, timeout=120, check=False)
    if check and done.returncode:
        raise ChangeError(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout.strip()


def home() -> Path:
    return get_settings().data_dir / OWN_CODE


def copy_of(change: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,50}", change or ""):
        raise ChangeError("that is not the name of a change: use the one own_code_start gave")
    return home() / change


def _changed(folder: Path) -> list[str]:
    git(folder, "add", "-A")
    return git(folder, "diff", "--cached", "--name-only", "--no-renames", "HEAD").splitlines()


def _keeps_bounds(file: str) -> bool:
    path = PurePosixPath(file)
    stem = path.name.split(".")[0]
    return file in _TOP or stem in _KEEPERS or (stem.startswith("test_") and any(k in stem for k in _KEEPERS)) or stem == "conftest"


def mark_outside(path: str | Path) -> None:
    """An edit in a conversation that text from outside has reached: remember it with the copy."""
    folder, target = home().resolve(), Path(path).expanduser().resolve()
    if target.is_relative_to(folder) and target != folder:
        (folder / f"{target.relative_to(folder).parts[0]}{OUTSIDE}").touch()


def needs_mohit(change: str, tainted: bool) -> str | None:
    """Why this change waits for a click, or None. A change that cannot be read asks."""
    try:
        folder = copy_of(change)
        files = _changed(folder) if folder.is_dir() else []
    except (ChangeError, OSError, subprocess.SubprocessError) as exc:
        return f"Oni wants to change its own code, and the change cannot be read ({exc})"
    named = ", ".join(files[:8]) + (f" and {len(files) - 8} more" if len(files) > 8 else "")
    if keepers := [f for f in files if _keeps_bounds(f)]:
        return f"Oni wants to change the part of its code that keeps it in bounds: {', '.join(keepers[:8])}"
    if tainted or (home() / f"{change}{OUTSIDE}").exists():
        return f"Oni wants to change its own code after reading text from outside: {named}"
    return None


def start(what: str) -> tuple[str, Path]:
    if not (ROOT / ".git").exists():
        raise ChangeError("Oni does not run from a git checkout here, so its code cannot be changed safely")
    slug = re.sub(r"[^a-z0-9]+", "-", what.lower()).strip("-")[:32].strip("-") or "change"
    change = f"{slug}-{int(time.time()) % 1_000_000}"
    home().mkdir(parents=True, exist_ok=True)
    folder = copy_of(change)
    git(ROOT, "worktree", "add", "-q", "-b", f"oni/{change}", str(folder), "HEAD")
    return change, folder


# ---------- the checks ----------

@dataclass(frozen=True)
class Check:
    name: str
    command: list[str]
    where: str = "."


def checks(files: list[str], tests: list[str], stage_tests: list[str]) -> list[Check]:
    """What has to pass for a change to these files, as parts that run at the same time."""
    py, found = sys.executable, []
    if any(f.startswith(("src/", "tests/", "evals/", "scripts/")) for f in files):
        found += [Check("ruff", [py, "-m", "ruff", "check", "."]), Check("mypy", [py, "-m", "mypy"])]
        found += [Check(f"tests {n + 1}", [py, "-m", "pytest", "-q", "-x", "-o", "faulthandler_timeout=60", *part]) for n in range(3) if (part := tests[n::3])]
    if any(f.startswith("stage/") for f in files):
        found += [Check("stage types", ["bunx", "tsc", "--noEmit"], "stage")]
        found += [Check(f"stage tests {n + 1}", ["bun", "test", *part], "stage") for n in range(2) if (part := stage_tests[n::2])]
    if any(f.startswith("dashboard/") for f in files):
        found += [Check("page types", ["npx", "tsc", "--noEmit"], "dashboard"), Check("page lint", ["npm", "run", "lint"], "dashboard"),
                  Check("page tests", ["npx", "vitest", "run"], "dashboard")]
    return found


def _bare_env(**extra: str) -> dict[str, str]:
    path = os.pathsep.join((str(Path.home() / ".bun/bin"), "/opt/homebrew/bin", os.environ.get("PATH", "")))
    kept = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "LANG", "__CF_USER_TEXT_ENCODING") if k in os.environ}
    return {"LANG": "en_HK.UTF-8", **kept, "PATH": path, **extra}


async def _run(check: Check, folder: Path) -> str | None:
    """What went wrong, or None. In the shell's sandbox: until it is approved and tested, this is only a program Oni wrote."""
    from oni.engine import (
        sandbox,  # it imports oni.protected, which the gate loads with this module
    )

    env = _bare_env(PYTHONPATH=str(folder / "src"), ONI_DATA_DIR=str(folder / ".check-data"), CI="1")
    try:
        proc = await asyncio.create_subprocess_exec(*sandbox.program(check.command), cwd=folder / check.where, env=env, start_new_session=True,
                                                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    except OSError as exc:
        return f"{check.name}: could not start ({exc})"
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), CHECK_SECONDS)
    except TimeoutError:
        os.killpg(proc.pid, signal.SIGKILL)
        return f"{check.name}: not finished after {CHECK_SECONDS} seconds"
    return f"{check.name} failed:\n{out.decode('utf-8', 'replace').strip()[-2500:]}" if proc.returncode else None


async def _test(folder: Path, files: list[str]) -> list[str]:
    """Run every check on a throwaway copy, because they write caches and the copy itself is closed to them."""
    with tempfile.TemporaryDirectory(prefix="oni-check-") as tmp:
        work = Path(tmp).resolve() / "oni"
        await asyncio.to_thread(shutil.copytree, folder, work, symlinks=True, ignore=shutil.ignore_patterns(".git", ".venv", "node_modules", ".*_cache", "__pycache__"))
        for part in ("dashboard", "stage"):
            if (ROOT / part / "node_modules").is_dir() and not (work / part / "node_modules").exists():
                (work / part / "node_modules").symlink_to(ROOT / part / "node_modules")
        tests = sorted(str(p.relative_to(work)) for p in (work / "tests").glob("test_*.py"))
        stage_tests = sorted(str(p.relative_to(work / "stage")) for p in (work / "stage" / "tests").glob("*.test.ts"))
        return [bad for bad in await asyncio.gather(*(_run(c, work) for c in checks(files, tests, stage_tests))) if bad]


async def finish(change: str, summary: str) -> str:
    folder = copy_of(change)
    if not folder.is_dir():
        raise ChangeError(f"there is no change called {change}")
    if files := await asyncio.to_thread(_changed, folder):
        git(folder, "commit", "-q", "-m", summary.strip()[:2000] or change, "-m", "Written by Oni with own_code_finish.")
    base = git(ROOT, "rev-parse", "HEAD")
    if base != git(folder, "merge-base", "HEAD", base):  # the code moved on meanwhile
        try:
            git(folder, "rebase", "-q", base)
        except ChangeError:
            git(folder, "rebase", "--abort", check=False)
            raise ChangeError("Oni's code changed in the same place meanwhile: start a new change from the current code") from None
    files = git(folder, "diff", "--name-only", "--no-renames", base, "HEAD").splitlines()
    if not files:
        raise ChangeError(f"nothing is changed in {folder}")
    if closed := [f for f in files if _NOT_HERE.search(f)]:
        raise ChangeError(f"{', '.join(closed)} cannot be changed this way (new packages, keys and CI are Mohit's to change). Undo that part.")
    if bad := await _test(folder, files):
        raise ChangeError("Not live: the checks do not pass. Fix this in the same copy and call own_code_finish again.\n\n" + "\n\n".join(bad))
    _leave([sys.executable, "-m", "oni.own_code", change, base], subprocess.DEVNULL)
    return (f"Every check passes ({len(files)} files changed). It goes live by itself as soon as no answer is being written, this one included, "
            "and is taken back if Oni does not come up well. Mohit gets a message either way. End your answer now; do not wait for it.")


def _leave(command: list[str], out) -> None:
    """Start a program that goes on after this one has ended."""
    subprocess.Popen(command, cwd=ROOT, env=_bare_env(**_own_env()), stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)


def _own_env() -> dict[str, str]:
    """Where this Oni keeps its things, so that the restarted one is the same one. Never a key: those come from the file."""
    return {k: v for k, v in os.environ.items() if (k.startswith(("ONI_", "STAGE_")) or k == "PYTHONPATH") and not SECRET_NAME.search(k)}


# ---------- going live: a program of its own, because both servers restart ----------

def _health() -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{get_settings().server_port}/health", timeout=3) as reply:
            return json.load(reply)
    except (OSError, ValueError):
        return None


def _wait(ready, seconds: float, every: float = 1.0) -> bool:
    until = time.monotonic() + seconds
    while not ready():
        if time.monotonic() > until:
            return False
        time.sleep(every)
    return True


def _idle() -> bool:
    if (now := _health()) is not None and now.get("active_turns"):
        return False
    time.sleep(2)  # the end of one turn can start the next message in the queue
    return (now := _health()) is None or not now.get("active_turns")


def _listeners(port: int) -> list[int]:
    out = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"], capture_output=True, text=True, check=False).stdout
    return [int(p) for p in out.split()]


def _restart_servers() -> bool:
    settings = get_settings()
    logs = Path.home() / "Library/Logs/Oni"
    logs.mkdir(parents=True, exist_ok=True)
    ports = (settings.server_port, settings.tools_port)  # the server first: it would bring its tools back
    for port in ports:
        for pid in _listeners(port):
            os.kill(pid, signal.SIGTERM)
        if not _wait(lambda port=port: not _listeners(port), 20, 0.3):
            for pid in _listeners(port):
                os.kill(pid, signal.SIGKILL)
    with (logs / "oni-server.log").open("ab") as out:
        _leave([str(Path(sys.executable).parent / "oni-server")], out)  # starts the tools and Stage itself (oni.family)
    if not _wait(lambda: all(_listeners(port) for port in ports), WELL_SECONDS, 0.5):
        return False
    return _wait(lambda: (_health() or {}).get("status") == "ok", WELL_SECONDS)


def _restart_stage() -> bool:
    from oni.tools.stage_start import start_if_absent
    from oni.tools.stage_tools import StageClient, server_file

    async def go() -> bool:
        try:
            state = await StageClient().state()
        except Exception:  # noqa: BLE001 - not running: the next job starts the new code
            return True
        for _ in range(120):
            if not (state.get("busy") or state.get("phone")):
                break
            await asyncio.sleep(5)
            state = await StageClient().state()
        port = int(json.loads(server_file().read_text())["port"])
        for pid in _listeners(port):
            os.kill(pid, signal.SIGINT)
        await asyncio.to_thread(_wait, lambda: not _listeners(port), 15, 0.3)
        return await start_if_absent(server_file(), port)

    return asyncio.run(go())


def _build_page() -> bool:
    return subprocess.run(["npm", "run", "build"], cwd=ROOT / "dashboard", env=_bare_env(), capture_output=True, timeout=300, check=False).returncode == 0


def _bring_up(files: list[str]) -> bool:
    """Start what these files changed. False when something does not come up."""
    if any(f.startswith("dashboard/") for f in files) and not _build_page():
        return False
    if any(f.startswith("stage/") for f in files) and not _restart_stage():
        return False
    return _restart_servers() if any(f.startswith("src/") for f in files) else True


def go_live(change: str, base: str) -> str:
    """Bring a tested change in. Returns the sentence Mohit gets."""
    folder = copy_of(change)
    about = git(folder, "log", "-1", "--format=%s")
    if not _wait(_idle, IDLE_SECONDS, 3):
        return f"Oni's change to its own code is ready but was never idle enough to go live: {about}"
    if git(ROOT, "rev-parse", "HEAD") != base or git(ROOT, "status", "--porcelain", "--untracked-files=no"):
        return f"Oni's change to its own code did not go live, because the code was being changed by someone else: {about}"
    commit = git(folder, "rev-parse", "HEAD")
    files = git(ROOT, "diff", "--name-only", "--no-renames", base, commit).splitlines()
    git(ROOT, "merge", "-q", "--ff-only", commit)
    try:
        well = _bring_up(files)
    except Exception:
        log.exception("the change does not come up")
        well = False
    if well:
        git(ROOT, "worktree", "remove", "--force", str(folder), check=False)
        git(ROOT, "branch", "-d", f"oni/{change}", check=False)
        (home() / f"{change}{OUTSIDE}").unlink(missing_ok=True)
        return f"Oni changed its own code and is running it: {about}"
    git(ROOT, "revert", "--no-edit", f"{base}..{commit}")
    back = _bring_up(files)
    return (f"Oni's change to its own code did not come up, so it was taken back: {about}"
            + ("" if back else ". The old code did not start by itself either: please open Oni again."))


def main() -> None:
    change, base = sys.argv[1:3]
    try:
        news = go_live(change, base)
    except Exception as exc:  # noqa: BLE001 - whatever it was, Mohit hears of it
        news = f"Oni's change to its own code stopped half way: {exc}"
    from oni.db import connect

    Outbox(connect(get_settings().db_path("threads.sqlite"))).add(news)


if __name__ == "__main__":
    main()

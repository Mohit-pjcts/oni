"""The file and shell tools Claude Code brings along, done by Oni itself for an engine that has none it can trust.

Codex has its own shell, but it runs inside Codex, where Oni's gate cannot stop it. So that one is off and Codex gets these:
the same names and argument names as Claude's (the prompts, the gate's rules and the dashboard already know them), run in
Oni's process after the gate said yes. They can do what Claude's can and no more. Shell commands and searches run inside
the macOS sandbox (:mod:`oni.engine.sandbox`).

A path is resolved *before* the gate sees it (:meth:`Builtins.settle`), links and ``..`` included, so the rule looks at the
file that will really be touched. Every shell command gets its own process group, killed when the command ends, times out or
the turn is stopped.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from oni.config import BILLING_KEYS, SECRET_NAME
from oni.engine import sandbox
from oni.engine.app_server import CODEX_BILLING_KEYS, kill_tree

MAX_CHARS = 30_000  # of one result, as in Claude Code
MAX_LINES = 2_000
MAX_LINE_CHARS = 2_000
MAX_FILES = 200
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TEXT_BYTES = 50 * 1024 * 1024
DEFAULT_TIMEOUT_MS, MAX_TIMEOUT_MS = 120_000, 600_000
IMAGES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__"}
GLOB_S = 60  # one search for file names; a whole disk takes longer than anybody waits

_PATH = "Absolute path, or one relative to this turn's folder."
SCHEMAS: dict[str, tuple[str, dict[str, Any], list[str]]] = {
    "Bash": (
        ("Run a shell command on Mohit's Mac (zsh) and return its output. Every call starts in this turn's folder: `cd` does not "
        "carry over, and nothing keeps running after the call returns. Prefer Read, Write, Edit, Glob and Grep for files."),
        {"command": {"type": "string"},
         "timeout": {"type": "integer", "description": f"Milliseconds; default {DEFAULT_TIMEOUT_MS}, at most {MAX_TIMEOUT_MS}."},
         "description": {"type": "string", "description": "What the command does, in a few words."}},
        ["command"]),
    "Read": (
        "Read a file: text with line numbers, an image (you see it), or a PDF's text.",
        {"file_path": {"type": "string", "description": _PATH},
         "offset": {"type": "integer", "description": "First line to read, from 1."},
         "limit": {"type": "integer", "description": f"How many lines; default {MAX_LINES}."},
         "pages": {"type": "string", "description": "PDF only: a page or range, e.g. \"3\" or \"1-5\"."}},
        ["file_path"]),
    "Write": (
        "Write a file, replacing what is there. Read an existing file first.",
        {"file_path": {"type": "string", "description": _PATH}, "content": {"type": "string"}},
        ["file_path", "content"]),
    "Edit": (
        "Replace exact text in a file you have read. old_string must occur exactly once unless replace_all is true.",
        {"file_path": {"type": "string", "description": _PATH}, "old_string": {"type": "string"}, "new_string": {"type": "string"},
         "replace_all": {"type": "boolean"}},
        ["file_path", "old_string", "new_string"]),
    "Glob": (
        "Find files by name pattern, newest first, e.g. \"**/*.md\".",
        {"pattern": {"type": "string"}, "path": {"type": "string", "description": "Folder to look in; default this turn's folder."}},
        ["pattern"]),
    "Grep": (
        "Search file contents with a regular expression.",
        {"pattern": {"type": "string"},
         "path": {"type": "string", "description": "File or folder to search; default this turn's folder."},
         "glob": {"type": "string", "description": "Only files whose name matches, e.g. \"*.py\"."},
         "output_mode": {"type": "string", "enum": ["content", "files_with_matches", "count"], "description": "Default files_with_matches."},
         "-i": {"type": "boolean", "description": "Ignore case."},
         "-n": {"type": "boolean", "description": "Line numbers with output_mode content; default true."},
         "-C": {"type": "integer", "description": "Lines of context around a match."},
         "head_limit": {"type": "integer", "description": "At most this many lines of output."}},
        ["pattern"]),
}


def schema(name: str) -> dict[str, Any]:
    _, properties, required = SCHEMAS[name]
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


@dataclass
class Output:
    """What a tool gives back: text, pictures as data URLs, and whether it worked."""

    text: str = ""
    ok: bool = True
    images: list[str] = field(default_factory=list)


def cut(text: str, limit: int = MAX_CHARS) -> str:
    """The start and the end of a long text: an error is usually in the last lines."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n\n[... {len(text) - 2 * half} characters left out ...]\n\n{text[-half:]}"


def child_env() -> dict[str, str]:
    """The environment for a command: no billing key, and none of Oni's own secrets from ``.env``."""
    return {k: v for k, v in os.environ.items() if k not in (*BILLING_KEYS, *CODEX_BILLING_KEYS) and not SECRET_NAME.search(k)}


class Builtins:
    """One turn's file and shell tools. ``shell_prefix`` is a program every command goes through (the eval's sandbox)."""

    def __init__(self, cwd: Path, shell_prefix: str | None = None) -> None:
        self.cwd, self.shell_prefix = cwd, shell_prefix
        self._read: dict[Path, int] = {}  # files this turn has seen, with their time of change
        self._stop = threading.Event()  # ends a walk through folders, which runs in a thread nobody can cancel

    # ---- before the gate ----------------------------------------------------------------------------------------

    def settle(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """The same call with its path spelled out: absolute, links followed. The gate and the tool then mean one file."""
        key = "file_path" if name in ("Read", "Write", "Edit") else "path"
        if name == "Bash" or not isinstance(args.get(key), str):
            return args
        return args | {key: str(self._real(args[key]))}

    def _real(self, raw: str) -> Path:
        return Path(os.path.realpath(self.cwd / os.path.expanduser(raw)))

    def cannot_work(self, name: str, args: dict[str, Any]) -> str | None:
        """Why this settled call is bound to fail, or None. Known before the gate, so that Mohit is not asked for nothing."""
        if name not in ("Write", "Edit"):
            return None
        path = Path(args["file_path"])
        try:
            if name == "Edit":
                return self._replaced(path, args)[1]
            if path.is_dir():
                return f"Error: {path} is a folder"
            return self._unseen(path) if path.exists() else None
        except (OSError, ValueError) as exc:
            return f"Error: {exc}"

    # ---- running ------------------------------------------------------------------------------------------------

    async def run(self, name: str, args: dict[str, Any], mac: bool = False) -> Output:
        """Run a settled call the gate let through. ``mac``: Mohit approved this command controlling other apps."""
        try:
            if name == "Bash":
                return await self._bash(args, mac)
            if name == "Grep":
                return await self._grep(args)
            if name in ("Read", "Write", "Edit"):
                path = Path(args["file_path"])
                if self._real(str(path)) != path:  # changed into a link while Mohit was asked
                    return Output(f"Error: {path} is not the file it was when this call was checked", ok=False)
                if name == "Read":
                    return await self._read_file(path, args)
                return await asyncio.to_thread(self._write if name == "Write" else self._edit, path, args)
            return await asyncio.to_thread(self._glob, args)
        except (OSError, ValueError) as exc:
            return Output(f"Error: {exc}", ok=False)
        except asyncio.CancelledError:
            self._stop.set()
            raise

    async def _bash(self, args: dict[str, Any], mac: bool) -> Output:
        if why := sandbox.missing():
            return Output(why, ok=False)
        timeout = min(max(int(args.get("timeout") or DEFAULT_TIMEOUT_MS), 1), MAX_TIMEOUT_MS) / 1000
        script = f"unset {' '.join((*BILLING_KEYS, *CODEX_BILLING_KEYS))}\n{args['command']}"  # a login shell's profile may set them again
        code, out = await self._process([self.shell_prefix, script] if self.shell_prefix else sandbox.command(script, mac), timeout)
        text = cut(out.rstrip()) or "(no output)"
        if code is None:
            text += f"\n\n[stopped after {timeout:g} seconds]"
        elif code:
            text += f"\n\n[exit code {code}]"
        if hint := sandbox.hint(out):
            text += f"\n\n{hint}"
        return Output(text, ok=code == 0)

    async def _process(self, command: list[str], timeout: float) -> tuple[int | None, str]:
        """Exit code (None: timed out) and output. The output goes to a file: a child left holding a pipe would block us."""
        with tempfile.TemporaryFile() as out:
            proc = await asyncio.create_subprocess_exec(
                *command, cwd=str(self.cwd), env=child_env(), stdin=asyncio.subprocess.DEVNULL, stdout=out,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True)
            code: int | None = None
            try:
                with contextlib.suppress(TimeoutError):
                    code = await asyncio.wait_for(proc.wait(), timeout)
            finally:
                await asyncio.shield(kill_tree(proc))
            size = out.seek(0, os.SEEK_END)
            out.seek(0)
            if size <= 4 * MAX_CHARS:
                return code, out.read().decode("utf-8", "replace")
            head = out.read(2 * MAX_CHARS)
            out.seek(size - 2 * MAX_CHARS)
            return code, head.decode("utf-8", "replace") + out.read().decode("utf-8", "replace")

    async def _read_file(self, path: Path, args: dict[str, Any]) -> Output:
        if path.is_dir():
            return Output(f"Error: {path} is a folder; use Glob to list it", ok=False)
        if not path.is_file():
            return Output(f"Error: {path} does not exist", ok=False)
        kind = mimetypes.guess_type(path.name)[0]
        if kind in IMAGES:
            if path.stat().st_size > MAX_IMAGE_BYTES:
                return Output(f"Error: {path.name} is larger than {MAX_IMAGE_BYTES // 1024 // 1024} MB; make a smaller copy first", ok=False)
            data = base64.b64encode(await asyncio.to_thread(path.read_bytes)).decode()
            return Output(f"[image {path.name}]", images=[f"data:{kind};base64,{data}"])
        if kind == "application/pdf":
            return await self._read_pdf(path, args.get("pages"))
        return await asyncio.to_thread(self._read_text, path, args)

    async def _read_pdf(self, path: Path, pages: str | None) -> Output:
        exe = shutil.which("pdftotext")
        if exe is None:
            return Output("Error: this Mac has no pdftotext, so Codex cannot read PDFs (install poppler)", ok=False)
        span: list[str] = []
        if pages:
            match = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", pages)
            if match is None:
                return Output('Error: pages must be a page or a range, like "3" or "1-5"', ok=False)
            span = ["-f", match[1], "-l", match[2] or match[1]]
        code, text = await self._process([exe, "-layout", *span, str(path), "-"], DEFAULT_TIMEOUT_MS / 1000)
        if code != 0:
            return Output(f"Error: could not read {path.name}: {text.strip()[:300]}", ok=False)
        return Output(cut(text) if text.strip() else f"{path.name} has no text on these pages (scanned pictures, probably)")

    def _read_text(self, path: Path, args: dict[str, Any]) -> Output:
        if path.stat().st_size > MAX_TEXT_BYTES:
            return Output(f"Error: {path.name} is larger than {MAX_TEXT_BYTES // 1024 // 1024} MB; look at a part of it with Grep or a shell command", ok=False)
        raw = path.read_bytes()
        if b"\0" in raw[:8000]:
            return Output(f"Error: {path.name} is a binary file", ok=False)
        self._read[path] = path.stat().st_mtime_ns
        lines = raw.decode("utf-8", "replace").splitlines()
        first = max(int(args.get("offset") or 1), 1)
        shown = lines[first - 1:first - 1 + max(int(args.get("limit") or MAX_LINES), 1)]
        if not shown:
            return Output(f"[{path.name} has {len(lines)} lines" + ("; it is empty]" if not lines else f", none from line {first}]"))
        text = "\n".join(f"{n:>6}\t{line[:MAX_LINE_CHARS]}" for n, line in enumerate(shown, first))
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS] + "\n[cut here; use offset and limit to read on]"
        elif first - 1 + len(shown) < len(lines):
            text += f"\n[{len(lines)} lines in all; use offset and limit to read on]"
        return Output(text)

    def _unseen(self, path: Path) -> str | None:
        """Why an existing file must be read (again) first, so nothing is overwritten blind."""
        if path not in self._read:
            return f"Error: read {path} before changing it"
        if path.stat().st_mtime_ns != self._read[path]:
            return f"Error: {path} has changed since you read it; read it again"
        return None

    def _write(self, path: Path, args: dict[str, Any]) -> Output:
        existed = path.exists()
        if existed and (why := self._unseen(path)):
            return Output(why, ok=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._save(path, args["content"])
        return Output(f"{'Updated' if existed else 'Created'} {path}")

    def _replaced(self, path: Path, args: dict[str, Any]) -> tuple[str, str | None, int]:
        """The file's text after this edit, why the edit is not possible, and how many places it changes."""
        if not path.is_file():
            return "", f"Error: {path} does not exist", 0
        if why := self._unseen(path):
            return "", why, 0
        old, new = args["old_string"], args["new_string"]
        with path.open(encoding="utf-8", newline="") as f:
            text = f.read()
        count = text.count(old) if old else 0
        if not count or old == new:
            return "", "Error: " + ("old_string and new_string are the same" if old and old == new else "old_string is not in the file"), 0
        if count > 1 and not args.get("replace_all"):
            return "", f"Error: old_string occurs {count} times; add surrounding text or set replace_all", 0
        return text.replace(old, new), None, count

    def _edit(self, path: Path, args: dict[str, Any]) -> Output:
        text, why, count = self._replaced(path, args)
        if why:
            return Output(why, ok=False)
        self._save(path, text)
        return Output(f"Replaced {count} occurrence{'s' if count > 1 else ''} in {path}")

    def _save(self, path: Path, text: str) -> None:
        # O_NOFOLLOW: a link put here since the check must not lead the write somewhere the gate never saw.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        self._read[path] = path.stat().st_mtime_ns

    def _glob(self, args: dict[str, Any]) -> Output:
        pattern, root = args["pattern"], Path(args.get("path") or self.cwd)
        if os.path.isabs(pattern := os.path.expanduser(pattern)):
            root, pattern = Path("/"), pattern.lstrip("/")
            fixed = list(Path(pattern).parts)
            while len(fixed) > 1 and not set(fixed[0]) & set("*?["):  # start the walk as deep as the pattern allows
                root /= fixed.pop(0)
            pattern = str(Path(*fixed))
        found: list[Path] = []
        deadline = time.monotonic() + GLOB_S
        for path in dict.fromkeys(self._matches(root, [part for part in Path(pattern).parts if part != "."], deadline)):
            found.append(path)
            if len(found) >= 20 * MAX_FILES:
                break
        found.sort(key=_changed, reverse=True)
        more = f"\n[{len(found) - MAX_FILES} more; narrow the pattern]" if len(found) > MAX_FILES else ""
        return Output("\n".join(str(p) for p in found[:MAX_FILES]) + more if found else "No files found")

    def _matches(self, folder: Path, parts: list[str], deadline: float) -> Iterator[Path]:
        """The files below this folder that fit. Path.glob would do the same, but cannot be stopped between two folders."""
        if self._stop.is_set():
            return
        if time.monotonic() > deadline:
            raise ValueError(f"the search took longer than {GLOB_S} seconds; narrow the path or the pattern")
        if not parts:
            return
        if parts[0] == "..":
            yield from self._matches(folder.parent, parts[1:], deadline)
            return
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:  # gone, or not Oni's to read
            return
        part, rest = parts[0], parts[1:]
        if part == "**":
            yield from self._matches(folder, rest or ["*"], deadline)
            for entry in entries:
                if entry.name not in SKIP_DIRS and entry.is_dir(follow_symlinks=False):
                    yield from self._matches(Path(entry.path), parts, deadline)
            return
        for entry in entries:
            if not fnmatchcase(entry.name, part):
                continue
            if rest and entry.name not in SKIP_DIRS and entry.is_dir():
                yield from self._matches(Path(entry.path), rest, deadline)
            elif not rest and entry.is_file():
                yield Path(entry.path)

    async def _grep(self, args: dict[str, Any]) -> Output:
        """Through ripgrep when it is installed, otherwise the Mac's own grep. The pattern follows ``-e`` and the path follows
        ``--``, so neither can turn into an option (ripgrep's ``--pre`` would run a program)."""
        mode, where = args.get("output_mode") or "files_with_matches", args.get("path") or str(self.cwd)
        rg = shutil.which("rg")
        command = [rg, "--no-config", "--no-messages", "--color=never", "--with-filename"] if rg else ["/usr/bin/grep", "-rEHIs", *(f"--exclude-dir={d}" for d in SKIP_DIRS)]
        command += {"files_with_matches": ["-l"], "count": ["-c"]}.get(mode, [] if args.get("-n") is False else ["-n"])
        if args.get("-i"):
            command.append("-i")
        if mode == "content" and args.get("-C"):
            command.append(f"-C{max(int(args['-C']), 0)}")
        if args.get("glob"):
            command.append(f"--glob={args['glob']}" if rg else f"--include={args['glob']}")
        command += ["-e", args["pattern"], "--", where]
        complaint = f"{command[0]}: "  # how grep starts a line about itself; on Linux that is a full path, like a result
        if not self.shell_prefix and not sandbox.missing():  # so that no search below a folder shows the keys in it
            command = sandbox.program(command)
        code, out = await self._process(command, DEFAULT_TIMEOUT_MS / 1000)
        if code is None:
            return Output("Error: the search took too long; narrow the path", ok=False)
        lines = out.splitlines()
        if mode == "count":
            lines = [line for line in lines if not line.endswith(":0")]
        if code > 1:  # some file could not be read, and the others are still an answer; or nothing worked
            lines = [line for line in lines if line.startswith(("/", "--")) and not line.startswith(complaint)]
        if code > 1 and not lines:
            return Output(f"Error: {cut(out.strip(), 500) or 'the pattern or the path is not valid'}", ok=False)
        limit = int(args.get("head_limit") or 0)
        return Output(cut("\n".join(lines[:limit] if limit > 0 else lines)) if lines else "No matches found")


def _changed(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:  # deleted since it was found
        return 0.0

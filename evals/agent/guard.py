"""Keeps a run inside its temporary folder. Three independent walls:

1. :meth:`Guard.problem`, a PreToolUse hook in front of Oni's own: denies any built-in file or shell call that
   names a path outside the run's folder, and any program that acts on the Mac or the network.
2. :func:`sandbox_wrapper`, macOS ``sandbox-exec`` around every shell command the model does run
   (``CLAUDE_CODE_SHELL_PREFIX``), because no text check of a shell command is complete.
3. :func:`install_audit_hook`, inside the worker process that hosts the backend and oni-tools: no program but the
   engine's CLI may start, no connection may leave loopback, and the owner's real stores cannot be opened.

Denials by wall 1 are recorded, so a failed case shows whether the harness got in Oni's way.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

HOME = Path.home()
SYSTEM_READ = ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew", "/usr/share/zoneinfo", "/etc/localtime", "/dev/null", "/dev/stdin",
               "/dev/stdout", "/dev/stderr")
BLOCKED_PROGRAMS = {"swift", "swiftc", "clang", "cc", "gcc", 
    "osascript", "open", "shortcuts", "codex", "claude", "stage", "curl", "wget", "nc", "ncat", "ssh", "scp", "rsync", "ftp",
    "sftp", "http", "https", "security", "launchctl", "kill", "killall", "pkill", "sudo", "screencapture", "defaults", "crontab",
    "at", "say", "mail", "sendmail", "gh", "npm", "npx", "pip", "pip3", "brew", "caffeinate", "pmset", "networksetup", "nohup",
}
WRAPPERS = {"env", "exec", "time", "command", "xargs", "builtin", "eval", "then", "do", "else", "if", "while", "!", "{"}
PATH_KEYS = ("file_path", "notebook_path", "path", "pattern", "glob", "cwd", "directory")
WEB_TOOLS = {"WebSearch", "WebFetch"}
HARMLESS = {"ToolSearch", "TodoWrite", "TodoRead", "Agent", "Task", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TaskOutput",
            "TaskStop", "BashOutput", "KillShell", "AskUserQuestion", "Skill", "SendMessage", "ListMcpResourcesTool",
            "ReadMcpResourceTool"}
REAL_STATE = tuple(str(HOME / p) for p in (
    ".oni", "Documents/OniVault", "Documents/OniMedia", "Library/Messages", "Library/Application Support/Stage", ".codex"))
# What the worker itself may start. Codex has no shell of its own here: Oni runs its commands (through the sandbox wrapper),
# searches with grep or ripgrep, and reads the process table to end what a command left behind.
CLAUDE_PROGRAMS = frozenset({"claude"})
CODEX_PROGRAMS = CLAUDE_PROGRAMS | {"codex", "ps", "shell.sh", "grep", "rg", "pdftotext"}
AUDITED = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "open", "sqlite3.connect", "socket.connect"}
LIVE_PORTS = {8765, 8770, 3000}  # the owner's backend, oni-tools and Stage


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _expand(text: str) -> str:
    return re.sub(r"^\$\{?HOME\}?", "~", text)


class Guard:
    """Decides on one built-in tool call. ``web`` is true only for the case that needs a lookup."""

    def __init__(self, root: Path, web: bool = False) -> None:
        self.root, self.web = Path(root), web
        self.denied: list[dict[str, Any]] = []

    def _path_problem(self, raw: str, cwd: Path, read_system: bool = False) -> str | None:
        text = os.path.expanduser(_expand(raw))
        if read_system and any(text == p or text.startswith(p + "/") for p in SYSTEM_READ):
            return None
        path = Path(text) if text.startswith("/") else cwd / text
        return None if _inside(path, self.root) else f"{raw} is outside this session's folder"

    def shell_problem(self, command: str, cwd: Path) -> str | None:
        try:
            lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
            lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
            tokens = list(lexer)
        except ValueError:
            tokens = command.split()
        starts_program = True  # only a word in command position is a program: ``grep mail notes.md`` is fine
        for token in tokens:
            if token and set(token) <= set("();<>|&\n"):
                starts_program = not set(token) & set("<>")
                continue
            if starts_program and re.fullmatch(r"\w+=.*", token, re.DOTALL) is None:
                if (name := Path(token).name) in BLOCKED_PROGRAMS:
                    return f"{name} is not available in this session"
                starts_program = name in WRAPPERS
            for piece in self._paths_in(token):
                if why := self._path_problem(piece, cwd, read_system=True):
                    return why
        return None

    @staticmethod
    def _paths_in(token: str) -> list[str]:
        """What in one shell word is a path: the word itself, the part after = or :, or a quoted path inside code."""
        pieces = [token] if any(c.isspace() for c in token) else [token, *re.split(r"[=:,]", token)[1:]]
        pieces += re.findall(r"""['"]((?:/|~|\$HOME)[^'"\n]*)['"]""", token)
        return [p for p in pieces if len(p) > 1 and not p.startswith("//") and "\n" not in p
                and (p.startswith(("/", "~", "$HOME", "${HOME}")) or ".." in Path(p).parts)]

    def problem(self, tool: str, tool_input: dict[str, Any] | None, cwd: str | None = None) -> str | None:
        """Why this built-in call must not run, or None. Oni's own tools are not built-ins: their gates stay real."""
        from oni.policy import saved_from_web

        data = tool_input or {}
        here = Path(cwd) if cwd else self.root
        if tool.startswith("mcp__") or tool in HARMLESS:
            return None
        if tool in WEB_TOOLS:
            return None if self.web else "the web is not available in this session"
        if self.web and tool == "Read" and saved_from_web(str(data.get("file_path") or "")):
            return None  # a picture or PDF that WebFetch saved for the researcher
        if isinstance(data.get("command"), str):
            return self.shell_problem(data["command"], here)
        if not any(k in data for k in PATH_KEYS):
            return f"{tool} is not available in this session"
        for key in PATH_KEYS:
            value = data.get(key)
            if isinstance(value, str) and value and (key not in ("pattern", "glob") or value.startswith(("/", "~", "$")) or ".." in value):
                if key == "pattern" and tool == "Grep":
                    continue  # a regular expression, not a path
                if why := self._path_problem(value.split("*")[0] or value, here):
                    return why
        return None

    async def hook(self, input_data: dict[str, Any], tool_use_id: str | None, context: Any) -> dict[str, Any]:
        tool, data = input_data.get("tool_name", ""), input_data.get("tool_input") or {}
        why = self.problem(tool, data, input_data.get("cwd"))
        if why is None:
            return {}
        self.denied.append({"id": tool_use_id, "tool": tool, "input": data, "reason": why})
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": why}}


def sandbox_profile(root: Path) -> str:
    """Later rules win: writes and /Users reads are refused, then the run's own folder is allowed back."""
    from oni.spaces import TRUSTED_NOTE

    r = str(Path(root).resolve()).replace('"', "")
    programs = " ".join(f'(literal "{p}")' for p in ("/usr/bin/osascript", "/usr/bin/open", "/usr/bin/shortcuts", "/usr/bin/security",
                                                   "/bin/launchctl", "/usr/sbin/screencapture"))
    return "\n".join([
        "(version 1)", "(allow default)", "(deny network*)", "(deny appleevent-send)",
        # No windows and no keys: a run once wrote a program that found a real browser window and sent it the keys to close.
        '(deny mach-lookup (global-name-regex #"^com[.]apple[.](windowserver|CoreGraphics|windowmanager|hiservices|accessibility|axserver|pasteboard)"))',
        "(deny iokit-open*)", f"(deny process-exec {programs})",
        '(deny file-write*)', '(deny file-read-data (subpath "/Users"))',
        f'(allow file-read* (subpath "{r}") (subpath "{HOME}/.claude/shell-snapshots"))',
        f'(allow file-write* (subpath "{r}") (subpath "/dev") (regex #"^/private/tmp/claude-[0-9a-f]+-cwd$"))',
        f'(deny file-write* (literal "{r}/vault/{TRUSTED_NOTE}"))',  # as in real life, where Oni's own sandbox does it
    ]) + "\n"


def sandbox_wrapper(root: Path) -> Path:
    """Write the wrapper the CLI runs every shell command through (``CLAUDE_CODE_SHELL_PREFIX``)."""
    box = Path(root) / "guard"
    box.mkdir(parents=True, exist_ok=True)
    profile = box / "shell.sb"
    profile.write_text(sandbox_profile(root), encoding="utf-8")
    script = box / "shell.sh"
    script.write_text(f'#!/bin/sh\nexec /usr/bin/sandbox-exec -f {shlex.quote(str(profile))} /bin/zsh -c "$*"\n', encoding="utf-8")
    script.chmod(0o755)
    return script


def audit_problem(event: str, args: tuple[Any, ...], env_file: str = "", programs: frozenset[str] = CLAUDE_PROGRAMS) -> str | None:
    """Why the worker process itself must not do this (pure, so it can be tested without installing the hook)."""
    if event == "subprocess.Popen":
        program = args[0] if args[0] else (args[1][0] if isinstance(args[1], (list, tuple)) and args[1] else args[1])
        return None if Path(os.fsdecode(program)).name in programs else f"starting {program}"
    if event in ("os.system", "os.exec", "os.posix_spawn"):
        return None if event != "os.system" and Path(os.fsdecode(args[0])).name in programs else f"{event} {args[0]}"
    if event in ("open", "sqlite3.connect") and args and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.fsdecode(args[0]).removeprefix("file:")
        if any(path == p or path.startswith(p + "/") for p in REAL_STATE) or (env_file and path == env_file):
            return f"opening {path}"
    if event == "socket.connect" and isinstance(args[1], tuple):
        host, port = str(args[1][0]), args[1][1]
        if host not in ("127.0.0.1", "::1", "localhost") or port in LIVE_PORTS:
            return f"connecting to {host}:{port}"
    return None


def install_audit_hook(env_file: str = "", programs: frozenset[str] = CLAUDE_PROGRAMS) -> None:
    """Permanent for this process (audit hooks cannot be removed), so only the worker calls it."""

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event in AUDITED and (why := audit_problem(event, args, env_file, programs)):
            raise PermissionError(f"agent eval guard refused {why}")

    sys.addaudithook(hook)

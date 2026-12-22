"""Which Vault notes a tool call touched, for the dashboard's live Vault graph.

Pure parsing of what the tools already return, so it needs no extra tool plumbing and works for any engine
that reports a tool's name, input and output text. Paths are relative to the Vault root; the dashboard drops
any it doesn't know, so a wrong guess here can't light up a note that isn't there.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# search_vault output lines look like "- Projects/Oni.md › Heading (related passage): …snippet…"
_SEARCH_LINE = re.compile(r"^- (.+?\.md)(?: › | \(related|: …|$)", re.MULTILINE)
# read_vault_note output starts with "[Projects/Oni.md]"
_READ_HEAD = re.compile(r"^\[([^\]\n]+\.md)\]")

# How oni-tools report a failure: as ordinary text, plain or still in an envelope (a preview may be cut before the envelope ends).
_FAILED = re.compile(r"""\s*(?:\[\{'type': 'text', 'text': ['"])?(?:\{"result":\s*")?Error: """)

_READ_BUILTINS = {"Read", "Glob", "Grep", "NotebookRead"}
_WRITE_BUILTINS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
MAX_PATHS = 12


def _short(name: str) -> str:
    return name.rsplit("__", 1)[-1]


def worked(name: str, ok: bool, said: str) -> bool:
    """Whether a finished call did what its name says. oni-tools never raise: a text that could not be sent comes back as
    "Error: ..." like any other answer, and must not be shown as sent. Other tools may well print "Error: " and be fine."""
    return ok and not (name.startswith("mcp__oni__") and _FAILED.match(said))


def vault_touch(name: str, tool_input: Any, output: str, vault_dir: Path | None) -> dict[str, Any] | None:
    """``{"kind": "search"|"read"|"write", "paths": [...]}`` for a finished tool call, or None if it touched no note."""
    short = _short(name)
    if short == "search_vault":
        paths = list(dict.fromkeys(_SEARCH_LINE.findall(output)))[:MAX_PATHS]
        return {"kind": "search", "paths": paths} if paths else None
    if short == "read_vault_note":
        m = _READ_HEAD.match(output)
        return {"kind": "read", "paths": [m.group(1)]} if m else None
    if short in ("write_vault_note", "update_vault_note", "vault_writeback", "delete_vault_note"):
        title = ""
        if isinstance(tool_input, dict):
            title = str(tool_input.get("title") or tool_input.get("note") or "")
        return {"kind": "write", "paths": [title if title.endswith(".md") else f"{title}.md"]} if title else None
    if vault_dir is not None and isinstance(tool_input, dict) and (short in _READ_BUILTINS or short in _WRITE_BUILTINS):
        raw = str(tool_input.get("file_path") or tool_input.get("path") or "")
        try:
            rel = Path(raw).expanduser().resolve().relative_to(vault_dir.resolve())
        except (ValueError, OSError):
            return None
        if rel.suffix == ".md":
            return {"kind": "write" if short in _WRITE_BUILTINS else "read", "paths": [str(rel)]}
    return None


def _unwrap(text: str) -> str:
    """oni-tools returns a tool's string as ``{"result": "..."}`` (escaped newlines and all): undo that, since the line
    patterns above only match the plain text."""
    if text.startswith('{"result"'):
        try:
            inner = json.loads(text).get("result")
        except (ValueError, AttributeError):
            return text
        return inner if isinstance(inner, str) else text
    return text


def result_text(content: Any) -> str:
    """The plain text of a tool result however the engine shaped it: a string, a list of text blocks, or a
    ``{"content": [...]}`` wrapper (and the ``{"result": ...}`` envelope oni-tools adds). Anything else becomes its ``str()``."""
    return _unwrap(_result_text(content))


def _result_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if "text" in content and isinstance(content["text"], str):
            return content["text"]
        return _result_text(content.get("content"))
    if isinstance(content, list):
        return "\n".join(part for part in (_result_text(c) for c in content) if part)
    text = getattr(content, "text", None)
    return text if isinstance(text, str) else str(content)


LIVE_TYPES = {"turn_started", "tool_use", "tool_result", "approval_request", "approval_resolved", "vault_touch",
              "taint", "result", "error", "engine_switch"}


def live_view(type_: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """The small, display-only form of an event for the dashboard's live graphs, or None if the graphs don't need it.
    Tool inputs and outputs are deliberately dropped: the graphs show which node is active, never its contents."""
    if type_ not in LIVE_TYPES:
        return None
    if type_ == "tool_use":
        tool_input = data.get("input")
        out = {"id": data.get("id"), "name": data.get("name"), "agent": data.get("agent")}
        if isinstance(tool_input, dict) and isinstance(tool_input.get("subagent_type"), str):
            out["subagent"] = tool_input["subagent_type"]
        return out
    if type_ == "tool_result":
        return {"id": data.get("id"), "ok": data.get("ok")}
    if type_ == "approval_request":
        return {"id": data.get("id"), "tool": data.get("tool")}
    if type_ == "approval_resolved":
        return {"id": data.get("id"), "approved": data.get("approved")}
    if type_ in ("result", "error"):
        return {"ok": type_ == "result" and not data.get("is_error")}
    return dict(data) if type_ == "vault_touch" else {}

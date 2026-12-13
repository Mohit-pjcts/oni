"""The phone channel (v1 Phase 21): iPhone Shortcuts <-> the Mac backend.

Governing platform constraint: Apple lets nothing remote open an app, URL or Shortcut on an iPhone
unprompted; only a LOCAL trigger (Action Button, Share Sheet, automation) can. So the three ``*_on_phone``
tools cannot open anything themselves: when a turn that came in through ``POST /phone/turn`` calls one, the
engine emits a ``phone_action`` event, the endpoint returns it in ``phone_actions``, and the calling Shortcut
executes it locally after speaking the reply. Health data is likewise push-only: the Shortcut posts a
snapshot when Mohit runs it, and ``get_latest_health_snapshot`` reads the latest, always stating its age.

Ungated by Mohit's v1 decision (STEPS 112): nothing here executes anything, it only describes an action.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from oni.config import get_settings
from oni.db import connect

# Prepended to the message of a turn that arrived through the phone channel. Server-constructed (not user or
# tool text), so it is plain context, not an instruction from untrusted content.
PHONE_MARKER = (
    "[This request came from Mohit's iPhone (Action Button / Share Sheet), spoken back to him. Keep the reply short "
    "and plain: no markdown, links or emoji. To open an app, URL or Shortcut, use open_app_on_phone / "
    "open_url_on_phone / run_shortcut_on_phone, NOT the Mac tools (they act on the Mac, not his phone). If an "
    "action needs his approval, say in one sentence it is waiting on the Mac or the Oni app; never ask for approval by voice.]"
)

ACTION_TOOLS = {
    "open_app_on_phone": lambda i: {"type": "open_app", "name": str(i.get("name", ""))},
    "open_url_on_phone": lambda i: {"type": "open_url", "url": str(i.get("url", ""))},
    "run_shortcut_on_phone": lambda i: {"type": "run_shortcut", "name": str(i.get("name", ""))},
}


def action_for(tool_name: str, tool_input: dict[str, Any] | None) -> dict[str, Any] | None:
    """The phone action a ``*_on_phone`` tool call describes, or None for any other tool."""
    build = ACTION_TOOLS.get(tool_name.rsplit("__", 1)[-1])
    return build(tool_input or {}) if build else None


def strip_marker(text: str) -> str:
    """Hide the channel marker from stored text shown in History or fed to memory review."""
    prefix = PHONE_MARKER + "\n\n"
    return text[len(prefix):] if text.startswith(prefix) else text


@dataclass(frozen=True)
class Snapshot:
    kind: str
    content: str
    synced_at: str


class PhoneStore:
    """Latest pushed snapshot per kind (just "health"), one row each, overwritten on every sync."""

    def __init__(self, path=None) -> None:
        self._db = connect(path or get_settings().db_path("phone.sqlite"))
        self._db.executescript(
            "CREATE TABLE IF NOT EXISTS snapshots (kind TEXT PRIMARY KEY, content TEXT NOT NULL, synced_at TEXT NOT NULL);"
        )

    def save(self, kind: str, content: str) -> Snapshot:
        at = datetime.now(UTC).isoformat()
        self._db.execute(
            "INSERT INTO snapshots(kind, content, synced_at) VALUES (?,?,?) "
            "ON CONFLICT(kind) DO UPDATE SET content=excluded.content, synced_at=excluded.synced_at",
            (kind, content, at),
        )
        return Snapshot(kind, content, at)

    def get(self, kind: str) -> Snapshot | None:
        r = self._db.execute("SELECT kind, content, synced_at FROM snapshots WHERE kind=?", (kind,)).fetchone()
        return Snapshot(**dict(r)) if r else None


def age_text(synced_at: str, now: float | None = None) -> str:
    seconds = max(0, (now or time.time()) - datetime.fromisoformat(synced_at).timestamp())
    if seconds < 90:
        return "just now"
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            n = int(seconds // size)
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "just now"

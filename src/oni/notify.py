"""``notify_me``: an iMessage to Mohit's OWN handle (PLAN decision 20).

The recipient is fixed by configuration (``ONI_NOTIFY_HANDLE``) and is never a tool argument,
so a prompt-injected turn cannot use this to message anyone else. That fixed recipient is why
it is exempt from the send-approval rule. First use needs the macOS Automation permission for
Messages (a one-time click on the system prompt).
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import time
from collections.abc import Callable
from functools import partial
from typing import Any

from oni.config import Settings, get_settings
from oni.db import Db

log = logging.getLogger(__name__)

MAX_CHARS = 2000  # a morning brief of eight lines has 850: at 600 its end was cut off, and it counted as delivered

# `on run` takes the handle and text as argv, so neither is ever spliced into script source.
_APPLESCRIPT = [
    "on run argv",
    "set theHandle to item 1 of argv",
    "set theText to item 2 of argv",
    'tell application "Messages"',
    "set theService to 1st service whose service type = iMessage",
    "set theBuddy to buddy theHandle of theService",
    "send theText to theBuddy",
    "end tell",
    "end run",
]

Sender = Callable[[str, str], tuple[bool, str]]


def _osascript_send(handle: str, text: str) -> tuple[bool, str]:
    cmd = ["osascript"]
    for line in _APPLESCRIPT:
        cmd += ["-e", line]
    cmd += [handle, text]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, shell=False, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout).strip()
    return True, ""


class Notifier:
    def __init__(self, settings: Settings | None = None, sender: Sender = _osascript_send) -> None:
        self._settings = settings or get_settings()
        self._sender = sender

    @property
    def configured(self) -> bool:
        return bool(self._settings.notify_handle)

    def notify(self, text: str) -> str:
        handle = self._settings.notify_handle
        if not handle:
            return "Error: ONI_NOTIFY_HANDLE is not set, so there is nowhere to send notifications."
        text = "\n".join(line for raw in text.splitlines() if (line := " ".join(raw.split())))  # one point a line stays one point a line
        if not text:
            return "Error: empty notification."
        if len(text) > MAX_CHARS:
            text = text[: MAX_CHARS - 1] + "…"
        ok, err = self._sender(handle, text)
        if not ok:
            hint = " (grant Terminal/Oni Automation access to Messages in System Settings)" if "not allowed" in err.lower() or "1743" in err else ""
            return f"Error: could not send the notification: {err}{hint}"
        return "Notified Mohit."


async def tell(notifier: Any, text: str, on_sent: Callable[[], object] | None = None) -> bool | None:
    """Send from background code, off the event loop (osascript can block for 30 s). Never raises.

    True = sent, False = the send failed (worth retrying later), None = there is no handle to send to (retrying cannot
    help). ``on_sent`` runs in the same worker thread right after a successful send, so a shutdown that cancels the
    caller cannot lose the fact that Mohit was already told. A standing problem is logged once, not on every retry."""
    def problem(what: str) -> None:
        if getattr(notifier, "last_problem", None) != what:
            notifier.last_problem = what
            log.warning("cannot message Mohit: %s", what)

    if not getattr(notifier, "configured", True):
        problem("ONI_NOTIFY_HANDLE is not set")
        return None

    def send() -> bool:
        out = str(notifier.notify(text) or "")
        if out.startswith("Error"):
            problem(out)
            return False
        notifier.last_problem = None
        if on_sent:
            on_sent()
        return True

    try:
        return await asyncio.to_thread(send)
    except Exception as exc:  # noqa: BLE001 - a broken notifier must not break what it reports on
        problem(f"{type(exc).__name__}: {exc}")
        return False


class Outbox:
    """Messages Mohit is owed. They live in the database of the store whose news they are, so a message is written in the
    same transaction as the change it reports and deleted once it is sent: neither a crash nor a failed send loses one."""

    def __init__(self, db: Db) -> None:
        self._db = db
        db.execute("CREATE TABLE IF NOT EXISTS outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, created_at REAL NOT NULL)")
        self._delivering = asyncio.Lock()

    def add(self, text: str) -> None:
        self._db.execute("INSERT INTO outbox(text, created_at) VALUES (?,?)", (text, time.time()))

    def pending(self) -> list[tuple[int, str]]:
        return [(r["id"], r["text"]) for r in self._db.execute("SELECT id, text FROM outbox ORDER BY id").fetchall()]

    def _drop(self, message_id: int) -> None:
        self._db.execute("DELETE FROM outbox WHERE id=?", (message_id,))

    async def deliver(self, notifier: Any) -> None:
        """Send what is waiting, oldest first. Stops at a failed send; the next call tries again."""
        async with self._delivering:  # a ticker and a run that just ended may both get here
            for mid, text in self.pending():
                sent = await tell(notifier, text, on_sent=partial(self._drop, mid))
                if sent is None:
                    self._drop(mid)  # nowhere to send it; the store still says what happened
                elif not sent:
                    return

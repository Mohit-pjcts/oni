"""``notify_me``: an iMessage to Mohit's OWN handle (PLAN decision 20).

The recipient is fixed by configuration (``ONI_NOTIFY_HANDLE``) and is never a tool argument,
so a prompt-injected turn cannot use this to message anyone else. That fixed recipient is why
it is exempt from the send-approval rule. First use needs the macOS Automation permission for
Messages (a one-time click on the system prompt).
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable

from oni.config import Settings, get_settings

MAX_CHARS = 600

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
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, shell=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout).strip()
    return True, ""


class Notifier:
    def __init__(self, settings: Settings | None = None, sender: Sender = _osascript_send) -> None:
        self._settings = settings or get_settings()
        self._sender = sender

    def notify(self, text: str) -> str:
        handle = self._settings.notify_handle
        if not handle:
            return "Error: ONI_NOTIFY_HANDLE is not set, so there is nowhere to send notifications."
        text = " ".join(text.split())
        if not text:
            return "Error: empty notification."
        if len(text) > MAX_CHARS:
            text = text[: MAX_CHARS - 1] + "…"
        ok, err = self._sender(handle, text)
        if not ok:
            hint = " (grant Terminal/Oni Automation access to Messages in System Settings)" if "not allowed" in err.lower() or "1743" in err else ""
            return f"Error: could not send the notification: {err}{hint}"
        return "Notified Mohit."

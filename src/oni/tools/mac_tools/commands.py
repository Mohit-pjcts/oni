"""How every Mac tool reaches the Mac: a fixed command as an argv list, never a shell, and errors as text."""

from __future__ import annotations

import re
import subprocess
import time
from datetime import datetime
from zoneinfo import ZoneInfo

TIMEOUT_SECONDS = 15
TELLS = re.compile(r'tell application "([^"]+)"')
STARTS_WITHIN = 5.0
TIMED_OUT = f"Error: command timed out after {TIMEOUT_SECONDS}s"


def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False)


def start_hidden(script: str) -> None:
    """Start the app a script talks to, hidden and behind everything, when it is not running.

    A script is meant to start it, but at times macOS answers "Application isn't running (-600)" instead (seen live: the
    calendar was missing from a morning brief). Done before the script and not after a failure: a second run could create
    the same event twice."""
    found = TELLS.search(script)
    if not found or run(["/usr/bin/pgrep", "-qx", found[1]]).returncode == 0:
        return
    run(["/usr/bin/open", "-g", "-j", "-a", found[1]])
    until = time.monotonic() + STARTS_WITHIN
    while run(["/usr/bin/pgrep", "-qx", found[1]]).returncode != 0 and time.monotonic() < until:
        time.sleep(0.1)


def run_osascript(script: str, args: list[str] | None = None, *, empty_ok: bool = False) -> str:
    """Run a fixed AppleScript template via `osascript -e <script> <args>`.

    `args` are passed as the script's own argv (read via `on run argv`) —
    never interpolated into `script`, which is always a hardcoded constant
    defined in this package, never model-provided text.

    `empty_ok`: when True, a genuinely empty stdout is returned as "" rather
    than falling back to the "(done)" placeholder — needed by callers (e.g.
    calendar_list_events) where an empty result is meaningful data ("no
    events in range"), not the absence of output from a fire-and-forget
    action.
    """
    try:
        start_hidden(script)
        result = run(["osascript", "-e", script, *(args or [])])
    except subprocess.TimeoutExpired:
        return TIMED_OUT
    except FileNotFoundError:
        return "Error: osascript not found (not running on macOS?)"

    if result.returncode != 0:
        return f"Error: {result.stderr.strip() or 'osascript failed'}"
    stripped = result.stdout.strip()
    if stripped:
        return stripped
    return "" if empty_ok else "(done)"


def open_with(*args: str, opened: str, failed: str) -> str:
    """Run macOS's own ``open`` with ``args``; return ``opened``, or an error that starts with ``failed``."""
    try:
        result = run(["open", *args])
    except subprocess.TimeoutExpired:
        return TIMED_OUT
    if result.returncode != 0:
        return f"Error: {failed}: {result.stderr.strip()}"
    return opened


def iso_datetime_argv(iso_str: str, tz_name: str) -> list[str]:
    """Convert an ISO 8601 datetime + IANA timezone into (year, month, day,
    seconds-since-midnight) argv components in the Mac's LOCAL system
    timezone. Calendar.app's AppleScript `date` type has no explicit
    per-event timezone property, so every event this package writes is
    anchored to whatever timezone this Mac is currently set to, regardless
    of what zone the caller's input was expressed in — this function does
    the conversion once, up front, so the AppleScript templates never need
    to reason about timezones at all.

    Raises ValueError (bad ISO string) or ZoneInfoNotFoundError (bad tz
    name) — callers catch both and return the failure as tool-result text,
    per CLAUDE.md's "tool errors are data, not exceptions" rule.
    """
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    local = dt.astimezone()
    seconds_since_midnight = local.hour * 3600 + local.minute * 60 + local.second
    return [str(local.year), str(local.month), str(local.day), str(seconds_since_midnight)]

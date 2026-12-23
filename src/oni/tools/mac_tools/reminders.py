"""Apple's Reminders app: list what is open, create a reminder with or without an alert."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfoNotFoundError

from oni.tools.mac_tools.commands import iso_datetime_argv, run_osascript

# Whole columns at once: asking reminder by reminder is one message to the app each. The fields are split by control characters, which
# no title holds, and a date is spelled out in numbers because its text follows the Mac's language.
_REMINDERS_LIST = """
on run argv
    set listName to item 1 of argv
    set fieldEnd to character id 31
    set rowEnd to character id 30
    set output to ""
    tell application "Reminders"
        if listName is "" then
            set targetLists to lists
        else
            set targetLists to {list listName}
        end if
        repeat with l in targetLists
            set listTitle to name of l
            tell (reminders of l whose completed is false) to set {titles, dues} to {name, due date}
            repeat with i from 1 to count of titles
                set d to item i of dues
                set dueText to ""
                if d is not missing value then set dueText to ((year of d) as text) & "-" & ((month of d as integer) as text) & "-" & ((day of d) as text) & "-" & ((time of d) as text)
                set output to output & listTitle & fieldEnd & dueText & fieldEnd & (item i of titles) & rowEnd
            end repeat
        end repeat
    end tell
    return output
end run
"""

MOST_SHOWN = 100

_REMINDERS_CREATE = """
on run argv
    set listName to item 1 of argv
    set theTitle to item 2 of argv
    set theNotes to item 3 of argv
    tell application "Reminders"
        if listName is "" then
            set targetList to default list
        else
            set targetList to list listName
        end if
        if theNotes is "" then
            make new reminder in targetList with properties {name:theTitle}
        else
            make new reminder in targetList with properties {name:theTitle, body:theNotes}
        end if
    end tell
    return "Created reminder: " & theTitle
end run
"""

# PLAN.md Phase 25: reminders_create's original two-property shape (name +
# optional body) can't express "remind me before X" at all — a live probe of
# Reminders.app's real AppleScript dictionary during Phase 25's scoping
# confirmed `due date` and `remind me date` both exist as settable
# properties (no location/geofence property exists at all, which is why
# this project's location-triggered-reminder idea was ruled out as a
# platform impossibility rather than built). Both are set to the SAME value
# here — Reminders.app's own UI ties "the date shown on a reminder" and
# "when it actually alerts" together when both are set this way, so setting
# only one of the two leaves the reminder either silently non-alerting or
# alerting with no visible date in the list view.
_REMINDERS_CREATE_WITH_REMINDER = """
on run argv
    set listName to item 1 of argv
    set theTitle to item 2 of argv
    set theNotes to item 3 of argv
    set remindDate to current date
    set day of remindDate to 1
    set year of remindDate to (item 4 of argv) as integer
    set month of remindDate to (item 5 of argv) as integer
    set day of remindDate to (item 6 of argv) as integer
    set time of remindDate to (item 7 of argv) as integer
    tell application "Reminders"
        if listName is "" then
            set targetList to default list
        else
            set targetList to list listName
        end if
        if theNotes is "" then
            make new reminder in targetList with properties {name:theTitle, due date:remindDate, remind me date:remindDate}
        else
            make new reminder in targetList with properties {name:theTitle, body:theNotes, due date:remindDate, remind me date:remindDate}
        end if
    end tell
    return "Created reminder: " & theTitle
end run
"""


def reminders_list(list_name: str = "") -> str:
    """List Mohit's open reminders with their list and due time, the soonest first; those without a date come last.

    Args:
        list_name: One Reminders list, or empty for all of them.
    """
    out = run_osascript(_REMINDERS_LIST, [list_name], empty_ok=True)
    if out.startswith("Error"):
        return out
    rows = [_reminder(row) for row in out.split("\x1e") if row.count("\x1f") >= 2]
    if not rows:
        return f"No open reminders in {list_name}." if list_name else "No open reminders in any list."
    rows.sort(key=lambda r: (r[0] is None, r[0] or datetime.max))
    lines = [f"- {title} [{where}]{_due(due, datetime.now())}" for due, where, title in rows]
    more = len(lines) - MOST_SHOWN
    return "\n".join(lines[:MOST_SHOWN]) + (f"\n({more} more are not shown: ask for one list by name)" if more > 0 else "")


def _due(due: datetime | None, now: datetime) -> str:
    if due is None:
        return ""
    if due.time() == time.min:  # a day without a time: it is due until that day is over
        return f", due {due:%a %-d %b %Y}" + (" (overdue)" if due.date() < now.date() else "")
    return f", due {due:%a %-d %b %Y %H:%M}" + (" (overdue)" if due < now else "")


def _reminder(row: str) -> tuple[datetime | None, str, str]:
    where, due, title = row.split("\x1f", 2)
    at = None
    if due:
        year, month, day, seconds = (int(n) for n in due.split("-"))
        at = datetime(year, month, day) + timedelta(seconds=seconds)
    return at, where, " ".join(title.split())


def reminders_create(
    title: str,
    list_name: str = "",
    notes: str = "",
    remind_at: str = "",
    timezone: str = "",
) -> str:
    """Create a reminder in Apple's Reminders app, with an alert when a time is given ("remind me at 6").

    Args:
        title: The reminder's title.
        list_name: The Reminders list, or empty for the default one.
        notes: Optional body text.
        remind_at: ISO 8601 date and time of the alert (e.g. '2026-07-30T08:00:00'), or empty for none.
        timezone: IANA name of the zone remind_at is in (e.g. 'Asia/Hong_Kong'). REQUIRED with remind_at.
    """
    if not remind_at:
        return run_osascript(_REMINDERS_CREATE, [list_name, title, notes])
    if not timezone:
        return "Error: timezone is required when remind_at is provided."
    try:
        components = iso_datetime_argv(remind_at, timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        return f"Error: could not parse remind_at/timezone: {exc}"
    return run_osascript(_REMINDERS_CREATE_WITH_REMINDER, [list_name, title, notes, *components])

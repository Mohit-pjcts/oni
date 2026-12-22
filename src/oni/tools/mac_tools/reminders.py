"""Apple's Reminders app: list what is open, create a reminder with or without an alert."""

from __future__ import annotations

from zoneinfo import ZoneInfoNotFoundError

from oni.tools.mac_tools.commands import iso_datetime_argv, run_osascript

_REMINDERS_LIST = """
on run argv
    set listName to item 1 of argv
    tell application "Reminders"
        if listName is "" then
            set targetList to default list
        else
            set targetList to list listName
        end if
        set output to ""
        repeat with r in (reminders of targetList whose completed is false)
            set output to output & (name of r) & "\n"
        end repeat
        return output
    end tell
end run
"""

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
    """List incomplete reminders in a Reminders list.

    Args:
        list_name: The Reminders list to read, or empty for the default list.
    """
    return run_osascript(_REMINDERS_LIST, [list_name])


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

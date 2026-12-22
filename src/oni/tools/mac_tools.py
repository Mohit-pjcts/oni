"""Mac-native control tools (ported from v1 `mac_tools.py`, Phase 4/13/22/25).

Every action is a fixed AppleScript, or an `open`/`shortcuts` CLI call, run as an argv list with
`shell=False`. Model-supplied data (a reminder title, a shortcut name) is passed as osascript's own
positional `argv`, never interpolated into script source. Calendar dates are built from numeric
components, never a locale-dependent string parse.

What changed in v2: the LangGraph `interrupt()` gates are gone. Approval is now `oni.policy`'s job
(`send_imessage`, `calendar_create_event`, `calendar_update_event` and `run_shortcut` always ask), shown
as an approval card with these tools' exact arguments. Deliberate, user-requested weakenings carry over
unchanged: `open_url_in_brave`, Apple `calendar_delete_event` and `compose_whatsapp` (it only opens a
pre-filled draft) are ungated. `read_imessages` reads `~/Library/Messages/chat.db` read-only (needs Full
Disk Access) and its output taints the turn. The v1 idempotency guard is dropped: it protected against
LangGraph re-running a node on a duplicate /resume, which v2's in-flight approval future cannot do.

UNVERIFIED against the live apps unless noted in STEPS.md: Messages/Photos/Contacts need a one-time
macOS Automation click; v1 never live-verified `send_imessage`, `photos_search` or `contacts_search`.
"""

from __future__ import annotations

import asyncio
import functools
import re
import sqlite3
import subprocess
import tempfile
import urllib.parse
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_TIMEOUT_SECONDS = 15


def _run_osascript(script: str, args: list[str] | None = None, *, empty_ok: bool = False) -> str:
    """Run a fixed AppleScript template via `osascript -e <script> <args>`.

    `args` are passed as the script's own argv (read via `on run argv`) —
    never interpolated into `script`, which is always a hardcoded constant
    defined in this module, never model-provided text.

    `empty_ok`: when True, a genuinely empty stdout is returned as "" rather
    than falling back to the "(done)" placeholder — needed by callers (e.g.
    calendar_list_events) where an empty result is meaningful data ("no
    events in range"), not the absence of output from a fire-and-forget
    action.
    """
    try:
        result = subprocess.run(
            ["osascript", "-e", script, *(args or [])],
            shell=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {_TIMEOUT_SECONDS}s"
    except FileNotFoundError:
        return "Error: osascript not found (not running on macOS?)"

    if result.returncode != 0:
        return f"Error: {result.stderr.strip() or 'osascript failed'}"
    stripped = result.stdout.strip()
    if stripped:
        return stripped
    return "" if empty_ok else "(done)"


# --- Open app (plain `open` CLI, no AppleScript needed) --------------------


def open_app(name: str) -> str:
    """Open (launch or bring to front) a macOS application by name.

    Args:
        name: The application's name, e.g. "Safari" or "Music".
    """
    try:
        result = subprocess.run(
            ["open", "-a", name],
            shell=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {_TIMEOUT_SECONDS}s"

    if result.returncode != 0:
        return f"Error: could not open '{name}': {result.stderr.strip()}"
    return f"Opened '{name}'"


# --- Music ------------------------------------------------------------

_MUSIC_PLAY = 'tell application "Music" to play'
_MUSIC_PAUSE = 'tell application "Music" to pause'
_MUSIC_NEXT = 'tell application "Music" to next track'
_MUSIC_PREVIOUS = 'tell application "Music" to previous track'
_MUSIC_NOW_PLAYING = """
tell application "Music"
    if player state is playing or player state is paused then
        return (name of current track) & " — " & (artist of current track) & " (" & (player state as text) & ")"
    else
        return "Nothing playing"
    end if
end tell
"""


def music_play() -> str:
    """Resume/play the current track in Music.app."""
    return _run_osascript(_MUSIC_PLAY)


def music_pause() -> str:
    """Pause playback in Music.app."""
    return _run_osascript(_MUSIC_PAUSE)


def music_next_track() -> str:
    """Skip to the next track in Music.app."""
    return _run_osascript(_MUSIC_NEXT)


def music_previous_track() -> str:
    """Go back to the previous track in Music.app."""
    return _run_osascript(_MUSIC_PREVIOUS)


def music_now_playing() -> str:
    """Report the currently playing (or paused) track in Music.app."""
    return _run_osascript(_MUSIC_NOW_PLAYING)


_MUSIC_PLAY_SONG = """
on run argv
    set songName to item 1 of argv
    set artistName to item 2 of argv
    tell application "Music"
        if artistName is "" then
            set theTracks to (every track of library playlist 1 whose name contains songName)
        else
            set theTracks to (every track of library playlist 1 whose name contains songName and artist contains artistName)
        end if
        if (count of theTracks) is 0 then
            return "No match found for: " & songName
        end if
        set theTrack to item 1 of theTracks
        play theTrack
        return "Playing: " & (name of theTrack) & " — " & (artist of theTrack)
    end tell
end run
"""

_MUSIC_PLAY_PLAYLIST = """
on run argv
    set playlistName to item 1 of argv
    tell application "Music"
        if not (exists playlist playlistName) then
            return "No playlist found named: " & playlistName
        end if
        play playlist playlistName
        return "Playing playlist: " & playlistName
    end tell
end run
"""


def music_play_song(song: str, artist: str = "") -> str:
    """Search the Music library for a song by name (optionally narrowed by
    artist) and play the first match.

    Args:
        song: Song title, or a substring of it, to search for.
        artist: Optional artist name to narrow the search.
    """
    return _run_osascript(_MUSIC_PLAY_SONG, [song, artist])


def music_play_playlist(name: str) -> str:
    """Play a playlist in Music.app by its exact name.

    Args:
        name: The playlist's exact name, as it appears in Music.app.
    """
    return _run_osascript(_MUSIC_PLAY_PLAYLIST, [name])


# --- Reminders --------------------------------------------------------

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
    return _run_osascript(_REMINDERS_LIST, [list_name])


def reminders_create(
    title: str,
    list_name: str = "",
    notes: str = "",
    remind_at: str = "",
    timezone: str = "",
) -> str:
    """Create a new reminder, optionally with a due date/alert time — use
    this whenever the request is "remind me at/before <time>", not just a
    plain checklist item.

    Args:
        title: The reminder's title.
        list_name: The Reminders list to add it to, or empty for the default list.
        notes: Optional notes/body text.
        remind_at: Optional ISO 8601 date/time (e.g. '2026-07-30T08:00:00')
            to set as the reminder's due date AND alert time — Reminders.app
            will notify at this time. Leave empty for a plain reminder with
            no due date/alert (this tool's original behavior).
        timezone: IANA timezone name (e.g. 'America/Los_Angeles') that
            remind_at is expressed IN — REQUIRED if remind_at is given,
            converted to this Mac's own system timezone before creating
            (Reminders.app has no separate per-reminder timezone field,
            same reasoning as this module's Apple Calendar tools).
    """
    if not remind_at:
        return _run_osascript(_REMINDERS_CREATE, [list_name, title, notes])
    if not timezone:
        return "Error: timezone is required when remind_at is provided."
    try:
        components = _iso_datetime_argv(remind_at, timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        return f"Error: could not parse remind_at/timezone: {exc}"
    return _run_osascript(_REMINDERS_CREATE_WITH_REMINDER, [list_name, title, notes, *components])


# --- Notes --------------------------------------------------------------

_NOTES_LIST = """
tell application "Notes"
    set output to ""
    repeat with n in notes
        set output to output & (name of n) & "\n"
    end repeat
    return output
end tell
"""

_NOTES_CREATE = """
on run argv
    set theTitle to item 1 of argv
    set theBody to item 2 of argv
    tell application "Notes"
        make new note with properties {name:theTitle, body:theBody}
    end tell
    return "Created note: " & theTitle
end run
"""


def notes_list() -> str:
    """List the titles of all notes in Notes.app."""
    return _run_osascript(_NOTES_LIST)


def notes_create(title: str, body: str = "") -> str:
    """Create a new note.

    Args:
        title: The note's title.
        body: Optional note body text.
    """
    return _run_osascript(_NOTES_CREATE, [title, body])


# --- Photos (Photos.app search/export — Phase 23) ---------------------------
#
# Same read/export precedent as Reminders/Notes above — ungated (read-only
# search + a local copy into workspace/, no external side effect). Uses
# Photos.app's own `search for <text>` command (matches the same
# people/places/objects/date-shaped search the app's own search bar
# performs) rather than iterating `media items` directly, which is a
# well-known slow operation over a large library. UNVERIFIED against the
# real app (PLAN.md Phase 23) — could not be live-tested while building
# this: any `osascript` call against Photos.app triggers the same
# first-run Automation permission dialog Messages.app's did (STEPS.md
# 105), needing the user's own click, which wasn't available while
# building autonomously.

_PHOTOS_SEARCH = """
on run argv
    set theQuery to item 1 of argv
    tell application "Photos"
        set foundItems to search for theQuery
        set output to ""
        set cnt to 0
        repeat with m in foundItems
            if cnt >= 30 then exit repeat
            set output to output & (id of m) & "|" & (filename of m) & "|" & ((date of m) as string) & "\n"
            set cnt to cnt + 1
        end repeat
        return output
    end tell
end run
"""

_PHOTOS_EXPORT_BY_ID = """
on run argv
    set theId to item 1 of argv
    set exportPath to item 2 of argv
    tell application "Photos"
        set theItem to media item id theId
        export {theItem} to POSIX file exportPath
    end tell
    return "Exported"
end run
"""


def photos_search(query: str) -> str:
    """Search Photos.app by text (Photos' own built-in search — matches
    people/places/objects/dates the way the app's own search bar does).
    Read-only; lists up to 30 matching items' id/filename/date. Use
    photos_export with an id from these results to actually export one
    into the workspace so it can be viewed.

    Args:
        query: Search text (e.g. "beach 2023", "dog", "Sarah").
    """
    return _run_osascript(_PHOTOS_SEARCH, [query], empty_ok=True)


# --- Contacts (Contacts.app search — Phase 25) ------------------------------
#
# Same read-only precedent as Reminders/Notes/Photos above — ungated. Added
# specifically to unblock cross-app workflows that need to resolve a name to
# a phone number without that number already being saved in this project's
# own long-term memory (the Vault already covers saved contacts; this covers
# everyone else in the user's real address book). Read-only, no create/
# update/delete — Contacts.app write access was never asked for and isn't
# built here. UNVERIFIED against the real app (same as Messages.app/
# Photos.app before it): an osascript call against Contacts.app triggers its
# own first-run Automation permission dialog, needing the user's own click.

_CONTACTS_SEARCH = """
on run argv
    set theQuery to item 1 of argv
    tell application "Contacts"
        set matchedPeople to (every person whose name contains theQuery)
        set output to ""
        set cnt to 0
        repeat with p in matchedPeople
            if cnt >= 10 then exit repeat
            set phoneList to ""
            repeat with ph in phones of p
                if phoneList is not "" then set phoneList to phoneList & ";"
                set phoneList to phoneList & (label of ph) & ":" & (value of ph)
            end repeat
            set output to output & (name of p) & "|" & phoneList & "\n"
            set cnt to cnt + 1
        end repeat
        return output
    end tell
end run
"""


def contacts_search(query: str) -> str:
    """Search Contacts.app by name. Read-only; lists up to 10 matching
    people with their saved phone numbers (label:number, semicolon-
    separated for a person with more than one number). Use this only when
    a name isn't already in the Vault — check what you already know
    first, since this is a slower, less certain source than a saved fact.

    Args:
        query: Name (or substring) to search for, e.g. "Rishabh".
    """
    return _run_osascript(_CONTACTS_SEARCH, [query], empty_ok=True)


# --- Apple Calendar (Calendar.app — Phase 13) -------------------------------
#
# NOT Google Calendar — see write_tools.py for that. Every date passed to or
# read from Calendar.app is built/parsed via numeric year/month/day/
# seconds-since-midnight components, never a locale-dependent AppleScript
# string-date parse; see this module's docstring for why. Read-back-before-
# gating for update mirrors write_tools.py's rule: an opaque event id alone
# is not human-vettable.

_CALENDAR_LIST_EVENTS = """
on run argv
    set daysAhead to (item 1 of argv) as integer
    set calName to item 2 of argv
    set startDate to (current date) - (1 * days)
    set endDate to (current date) + (daysAhead * days)
    set output to ""
    tell application "Calendar"
        if calName is "" then
            set calList to calendars
        else
            set calList to {calendar calName}
        end if
        repeat with cal in calList
            set theEvents to (every event of cal whose start date > startDate and start date < endDate)
            repeat with ev in theEvents
                set evLoc to ""
                try
                    set evLoc to location of ev
                    if evLoc is missing value then set evLoc to ""
                end try
                set output to output & (summary of ev) & "|" & ((start date of ev) as string) & "|" & ((end date of ev) as string) & "|" & (name of cal) & "|" & (id of ev) & "|" & evLoc & "\n"
            end repeat
        end repeat
    end tell
    return output
end run
"""

_CALENDAR_GET_EVENT = """
on run argv
    set theId to item 1 of argv
    tell application "Calendar"
        repeat with cal in calendars
            set theEvents to (every event of cal whose id is theId)
            if (count of theEvents) > 0 then
                set ev to item 1 of theEvents
                set evLoc to ""
                try
                    set evLoc to location of ev
                    if evLoc is missing value then set evLoc to ""
                end try
                set evDesc to ""
                try
                    set evDesc to description of ev
                    if evDesc is missing value then set evDesc to ""
                end try
                set sDate to start date of ev
                set eDate to end date of ev
                return (summary of ev) & "|" & (sDate as string) & "|" & (eDate as string) & "|" & (name of cal) & "|" & evLoc & "|" & evDesc & "|" & (year of sDate) & "|" & (month of sDate as integer) & "|" & (day of sDate) & "|" & (time of sDate) & "|" & (year of eDate) & "|" & (month of eDate as integer) & "|" & (day of eDate) & "|" & (time of eDate)
            end if
        end repeat
        return "NOTFOUND"
    end tell
end run
"""

_CALENDAR_CREATE_EVENT = """
on run argv
    set calName to item 1 of argv
    set evTitle to item 2 of argv
    set evLoc to item 3 of argv
    set evDesc to item 4 of argv
    set sDate to current date
    set day of sDate to 1
    set year of sDate to (item 5 of argv) as integer
    set month of sDate to (item 6 of argv) as integer
    set day of sDate to (item 7 of argv) as integer
    set time of sDate to (item 8 of argv) as integer
    set eDate to current date
    set day of eDate to 1
    set year of eDate to (item 9 of argv) as integer
    set month of eDate to (item 10 of argv) as integer
    set day of eDate to (item 11 of argv) as integer
    set time of eDate to (item 12 of argv) as integer
    tell application "Calendar"
        tell calendar calName
            set newEvent to make new event with properties {summary:evTitle, start date:sDate, end date:eDate, location:evLoc, description:evDesc}
            return id of newEvent
        end tell
    end tell
end run
"""

_CALENDAR_UPDATE_EVENT = """
on run argv
    set theId to item 1 of argv
    set newTitle to item 2 of argv
    set newLoc to item 3 of argv
    set newDesc to item 4 of argv
    set sDate to current date
    set day of sDate to 1
    set year of sDate to (item 5 of argv) as integer
    set month of sDate to (item 6 of argv) as integer
    set day of sDate to (item 7 of argv) as integer
    set time of sDate to (item 8 of argv) as integer
    set eDate to current date
    set day of eDate to 1
    set year of eDate to (item 9 of argv) as integer
    set month of eDate to (item 10 of argv) as integer
    set day of eDate to (item 11 of argv) as integer
    set time of eDate to (item 12 of argv) as integer
    tell application "Calendar"
        repeat with cal in calendars
            set theEvents to (every event of cal whose id is theId)
            if (count of theEvents) > 0 then
                set ev to item 1 of theEvents
                set summary of ev to newTitle
                set location of ev to newLoc
                set description of ev to newDesc
                set start date of ev to sDate
                set end date of ev to eDate
                return "updated"
            end if
        end repeat
        return "NOTFOUND"
    end tell
end run
"""

_CALENDAR_DELETE_EVENT = """
on run argv
    set theId to item 1 of argv
    tell application "Calendar"
        repeat with cal in calendars
            set theEvents to (every event of cal whose id is theId)
            if (count of theEvents) > 0 then
                delete item 1 of theEvents
                return "deleted"
            end if
        end repeat
        return "NOTFOUND"
    end tell
end run
"""


def _iso_datetime_argv(iso_str: str, tz_name: str) -> list[str]:
    """Convert an ISO 8601 datetime + IANA timezone into (year, month, day,
    seconds-since-midnight) argv components in the Mac's LOCAL system
    timezone. Calendar.app's AppleScript `date` type has no explicit
    per-event timezone property, so every event this module writes is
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


def _calendar_get_event(event_id: str) -> dict | None:
    """Read back an event's REAL current content by id — used before every
    update gate, mirroring write_tools.py's _read_back_event. Returns None
    if the event can't be found or the response can't be parsed; callers
    must refuse to proceed rather than show a gate with guessed content."""
    raw = _run_osascript(_CALENDAR_GET_EVENT, [event_id], empty_ok=True)
    if not raw or raw.startswith("Error:") or raw == "NOTFOUND":
        return None
    parts = raw.split("|")
    if len(parts) != 14:
        return None
    (
        title,
        start_display,
        end_display,
        calendar_name,
        location,
        description,
        s_year,
        s_month,
        s_day,
        s_time,
        e_year,
        e_month,
        e_day,
        e_time,
    ) = parts
    return {
        "title": title,
        "start": start_display,
        "end": end_display,
        "calendar": calendar_name,
        "location": location,
        "description": description,
        "start_components": [s_year, s_month, s_day, s_time],
        "end_components": [e_year, e_month, e_day, e_time],
    }


def _format_calendar_events(raw: str) -> str:
    lines = [line for line in raw.split("\n") if line.strip()]
    if not lines:
        return "No events found in that range."
    formatted = []
    for line in lines:
        parts = line.split("|")
        if len(parts) < 5:
            continue
        title, start, end, cal, event_id = parts[0], parts[1], parts[2], parts[3], parts[4]
        location = parts[5] if len(parts) > 5 else ""
        entry = f"- {title} | {start} → {end} | calendar={cal} | id={event_id}"
        if location:
            entry += f" | location={location}"
        formatted.append(entry)
    return "\n".join(formatted)


def calendar_list_events(days_ahead: int = 7, calendar_name: str = "") -> str:
    """List upcoming events on Apple Calendar (Calendar.app — the local/
    iCloud/Exchange calendars on this Mac, NOT Google Calendar; use the
    life-admin specialist's tools for Google Calendar).

    Args:
        days_ahead: How many days forward from now to look (default 7).
        calendar_name: Restrict to one calendar by its exact name, or empty
            for all calendars.
    """
    raw = _run_osascript(_CALENDAR_LIST_EVENTS, [str(days_ahead), calendar_name], empty_ok=True)
    if raw.startswith("Error:"):
        return raw
    return _format_calendar_events(raw)


def calendar_create_event(
    title: str,
    start: str,
    end: str,
    timezone: str,
    calendar_name: str,
    location: str = "",
    notes: str = "",
) -> str:
    """Create an event on Apple Calendar (Calendar.app — NOT Google
    Calendar). Mohit is asked to approve this, with the exact details shown, before it runs.

    Args:
        title: Event title.
        start: Start time, ISO 8601 (e.g. '2026-07-20T15:00:00').
        end: End time, ISO 8601.
        timezone: IANA timezone name the start/end times above are IN (e.g.
            'America/Los_Angeles') — converted to this Mac's own system
            timezone before creating, since Calendar.app events have no
            separate per-event timezone field.
        calendar_name: Exact name of the Calendar.app calendar to create the
            event on (e.g. 'Home', 'Work') — use calendar_list_events to see
            valid names.
        location: Optional location text.
        notes: Optional notes/description text.
    """
    try:
        start_components = _iso_datetime_argv(start, timezone)
        end_components = _iso_datetime_argv(end, timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        return f"Error: could not parse start/end/timezone: {exc}"

    result = _run_osascript(
        _CALENDAR_CREATE_EVENT,
        [calendar_name, title, location, notes, *start_components, *end_components],
    )
    if result.startswith("Error:"):
        return result
    return f"Created event '{title}' on calendar '{calendar_name}' (id={result})"


def calendar_update_event(
    event_id: str,
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    timezone: str | None = None,
    location: str | None = None,
    notes: str | None = None,
) -> str:
    """Update an existing Apple Calendar event by id (from
    calendar_list_events). Mohit is asked to approve this, with the exact details shown, before it runs. Only pass the
    fields you want to change; all others stay as they are.

    Args:
        event_id: Id of the event to update (from calendar_list_events).
        title: New title, if changing.
        start: New start time (ISO 8601), if changing.
        end: New end time (ISO 8601), if changing.
        timezone: IANA timezone the new start/end above are IN — required if
            either start or end is provided.
        location: New location, if changing.
        notes: New notes/description, if changing.
    """
    current = _calendar_get_event(event_id)
    if current is None:
        return f"Error: could not read back event {event_id!r} to confirm — refusing to proceed blind."

    if (start is not None or end is not None) and not timezone:
        return "Error: timezone is required when changing start or end."

    changes: dict[str, str] = {}
    if title is not None:
        changes["title"] = title
    if start is not None:
        changes["start"] = start
    if end is not None:
        changes["end"] = end
    if location is not None:
        changes["location"] = location
    if notes is not None:
        changes["description"] = notes
    if not changes:
        return "Nothing to update — no fields were provided."

    zone = timezone or ""  # checked above: it is set whenever start or end is
    final_title = title if title is not None else current["title"]
    final_location = location if location is not None else current["location"]
    final_notes = notes if notes is not None else current["description"]
    try:
        start_components = _iso_datetime_argv(start, zone) if start is not None else current["start_components"]
        end_components = _iso_datetime_argv(end, zone) if end is not None else current["end_components"]
    except (ValueError, ZoneInfoNotFoundError) as exc:
        return f"Error: could not parse start/end/timezone: {exc}"

    result = _run_osascript(
        _CALENDAR_UPDATE_EVENT,
        [event_id, final_title, final_location, final_notes, *start_components, *end_components],
    )
    if result.startswith("Error:"):
        return result
    if result == "NOTFOUND":
        return f"Error: event {event_id!r} no longer exists."
    return f"Updated event '{final_title}' (id={event_id})"


def calendar_delete_event(event_id: str) -> str:
    """Delete an existing Apple Calendar event by id (from
    calendar_list_events). UNGATED — deletes immediately, no confirmation —
    at the user's own explicit request (2026-08-25), the same category of
    deliberate weakening as open_url_in_brave's Phase 13 decision and
    run_shortcut_on_phone's Phase 21 one. Still reads the event back first
    purely to report what was deleted / refuse cleanly if the id no longer
    resolves, not as a confirmation step.

    Args:
        event_id: Id of the event to delete (from calendar_list_events).
    """
    current = _calendar_get_event(event_id)
    if current is None:
        return f"Error: could not find event {event_id!r}."

    result = _run_osascript(_CALENDAR_DELETE_EVENT, [event_id])
    if result.startswith("Error:"):
        return result
    if result == "NOTFOUND":
        return f"Error: event {event_id!r} no longer exists."
    return f"Deleted event '{current['title']}' (id={event_id})"


# --- Browser: open-only navigation in Brave (Phase 13) ----------------------
#
# NARROW scope, deliberately: open/navigate only, no clicking/typing/
# form-fill/scraping — that's a separate, sandboxed project if ever. See this
# module's docstring for the 2026-07-15 checkpoint decision that this tool
# ships UNGATED, an explicitly accepted gap against the plan's own
# injection-navigation requirement, not an oversight.


def open_url_in_brave(url: str) -> str:
    """Open a URL in Brave Browser — opens/navigates only, no clicking,
    typing, form-filling, or scraping.

    Args:
        url: The URL to open, including scheme (e.g. 'https://example.com').
    """
    try:
        result = subprocess.run(
            ["open", "-a", "Brave Browser", url],
            shell=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {_TIMEOUT_SECONDS}s"

    if result.returncode != 0:
        return f"Error: could not open '{url}' in Brave: {result.stderr.strip()}"
    return f"Opened in Brave: {url}"


# --- Shortcuts -------------------------------------------------------------

# There is no scriptable way to author a Shortcut's actual logic — the
# `shortcuts` CLI only supports list/run/view, and the create-shortcut URL
# scheme does NOT accept a name (or any other) parameter: confirmed
# empirically (not assumed from docs) by opening it with `?name=...` and
# visually checking the editor — it comes up with a blank "Title"
# placeholder regardless. So create_shortcut only ever opens a blank editor
# for the user to build and save themselves; it can't pre-fill anything or
# finish the job unattended, which is also why it's ungated (same reasoning
# as open_app — nothing real exists until the user manually completes it).


def create_shortcut() -> str:
    """Open the Shortcuts app's editor to start creating a new Shortcut.
    This only opens a blank editor — you cannot pre-fill a name or actions,
    and the user must build and save it themselves; nothing is created
    automatically."""
    try:
        result = subprocess.run(
            ["open", "shortcuts://create-shortcut"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {_TIMEOUT_SECONDS}s"

    if result.returncode != 0:
        return f"Error: could not open the Shortcuts editor: {result.stderr.strip()}"
    return (
        "Opened a blank Shortcut in the Shortcuts editor — name it and add "
        "actions yourself, then save it."
    )


def run_shortcut(name: str) -> str:
    """Run a named macOS Shortcut. Mohit is asked to approve this, with the exact details shown, before it runs.

    Args:
        name: The exact name of the Shortcut to run, as it appears in the
            Shortcuts app.
    """
    try:
        result = subprocess.run(
            ["shortcuts", "run", name],
            shell=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"Error: shortcut timed out after {_TIMEOUT_SECONDS}s"
    except FileNotFoundError:
        return "Error: 'shortcuts' CLI not found (requires macOS 12+)"

    if result.returncode != 0:
        return f"Error: shortcut '{name}' failed: {result.stderr.strip()}"
    return result.stdout.strip() or f"Ran shortcut: {name}"


# --- Messages (iMessage) — Phase 22 -----------------------------------------

_IMESSAGE_SEND = """
on run argv
    set theRecipient to item 1 of argv
    set theText to item 2 of argv
    tell application "Messages"
        set targetService to 1st service whose service type = iMessage
        set targetBuddy to buddy theRecipient of targetService
        send theText to targetBuddy
    end tell
    return "Sent"
end run
"""


def send_imessage(
    recipient: str,
    message: str,
) -> str:
    """Send an iMessage via Messages.app. Mohit is asked to approve this, with the exact details shown, before it runs. There is no way to read past
    message content with this tool — only sending is supported (see this
    module's own docstring for why).

    Args:
        recipient: Phone number or email address the recipient uses for
            iMessage, exactly as it would be typed into Messages.app.
        message: The message text to send.
    """
    return _run_osascript(_IMESSAGE_SEND, [recipient, message])


# --- iMessage READ, via direct chat.db access (open decision, resolved) ----
#
# The module docstring above documents why send-only shipped in Phase 22:
# Messages.app's AppleScript dictionary doesn't reliably expose message
# HISTORY, only sending. This closes that gap the way the docstring itself
# named as the only real option — direct read-only SQLite access to
# `~/Library/Messages/chat.db` — accepting the two real costs that come
# with it, not glossing over them: (1) it needs a Full Disk Access TCC
# grant, a different permission model from every osascript-based tool in
# this module; (2) the schema is genuinely undocumented and Apple can
# change it in any macOS update with no notice, unlike an AppleScript
# dictionary which at least has version history. Live-verified against a
# real chat.db (11MB, real conversation history) before shipping — not
# guessed at from a schema dump alone.
#
# Opened with `mode=ro` in the connection URI specifically, not just "don't
# call .commit()" — a read-only URI mode makes a write structurally
# impossible at the SQLite level, the same "close the vector at the
# execution layer" posture this project's whole threat model is built on.
# WAL mode (confirmed live) means this is safe to open for reading
# alongside Messages.app itself still having the file open and writing to
# it — SQLite's own WAL design supports concurrent readers without lock
# contention or corruption risk.

_CHAT_DB_PATH = Path.home() / "Library" / "Messages" / "chat.db"
_MAX_IMESSAGE_RESULTS = 20

# Apple's own SQLite epoch for `message.date`/`chat_message_join.message_date`
# is nanoseconds since 2001-01-01, not the Unix epoch — confirmed live
# against real message timestamps, not assumed from documentation (Apple
# doesn't document this column at all).
_APPLE_EPOCH_OFFSET_SECONDS = 978_307_200

# A chat's `chat_identifier` IS the phone number/email directly for a 1:1
# conversation (confirmed live against real chat rows, e.g. "+15022701385")
# — no need to join through `handle` at all for the common case this tool
# supports (a single contact's conversation, not a group thread).
_PHONE_OR_EMAIL_RE = re.compile(r"^[+\d][\d\s().-]*$|^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _looks_like_contact_identifier(value: str) -> bool:
    return bool(_PHONE_OR_EMAIL_RE.match(value.strip()))


def _resolve_chat_identifier(contact: str) -> str | None:
    """Returns a phone number/email suitable for `chat.chat_identifier`, or
    None if `contact` isn't already one and Contacts.app has no match.
    Reuses `contacts_search`'s own AppleScript rather than a second
    implementation — same "Name|label:number;label:number" output it
    already returns, parsed here for its first match's first number."""
    contact = contact.strip()
    if _looks_like_contact_identifier(contact):
        return contact
    raw = _run_osascript(_CONTACTS_SEARCH, [contact], empty_ok=True)
    first_line = next((line for line in raw.splitlines() if line.strip()), "")
    if "|" not in first_line:
        return None
    _name, _, phones = first_line.partition("|")
    first_phone = next((p for p in phones.split(";") if p), None)
    if not first_phone or ":" not in first_phone:
        return None
    _label, _, number = first_phone.partition(":")
    return number.strip() or None


def _extract_message_text(text: str | None, attributed_body: bytes | None) -> str | None:
    """Modern macOS stores most real message text in `attributedBody` (an
    NSKeyedArchiver "streamtyped"-encoded NSAttributedString), NOT the
    plain `text` column - confirmed live: only ~28% of a real 30-day
    sample had `text` populated at all, while `attributedBody` was present
    on every one of them. `text` is preferred when present (fast, exact).

    The fallback parses the archiver's own real binary layout on the RAW
    bytes (never a lossy utf-8-decoded-with-replace string, which corrupts
    the very length-prefix bytes being parsed) - reverse-engineered and
    validated live against this Mac's own real chat.db, not guessed at
    from a schema dump: find the LAST "NSString" class marker (there are
    two, in order, for an NSMutableString - "NSMutableString" then
    "NSString" as its declared superclass; taking the FIRST one instead
    lands inside that class-hierarchy preamble rather than the real
    payload, a real bug caught by testing against actual multi-class
    blobs, not single-class ones alone). The `+` (0x2B) marker right after
    it introduces the string payload, whose length is typedstream-encoded:
    a byte <0x80 IS the length directly (short strings); 0x81/0x82 mean
    "the following 1/2 bytes (big-endian) are the length" (longer strings,
    e.g. non-ASCII text whose UTF-8 byte length exceeds 127). Verified
    live at a 99.5%+ success rate across a random 2,000-message sample of
    this Mac's real history (English and Chinese text, URLs, verification
    codes) - still NOT guaranteed for every message (a small residual
    failure rate remains, and Apple could change this format in any macOS
    update with no notice), which is exactly the "undocumented, version-
    fragile internal schema" risk the module docstring already names.
    Returns None (never raises, never returns partial garbage) when
    extraction doesn't yield anything usable."""
    if text:
        return text
    if not attributed_body:
        return None
    idx = attributed_body.rfind(b"NSString")
    if idx == -1:
        return None
    tail = attributed_body[idx + 8 : idx + 8 + 6]
    plus = tail.find(b"+")
    if plus == -1:
        return None
    pos = idx + 8 + plus + 1
    if pos >= len(attributed_body):
        return None
    length_byte = attributed_body[pos]
    if length_byte < 0x80:
        length, start = length_byte, pos + 1
    elif length_byte == 0x81:
        if pos + 2 >= len(attributed_body):
            return None
        length, start = attributed_body[pos + 1], pos + 3
    elif length_byte == 0x82:
        if pos + 3 >= len(attributed_body):
            return None
        length, start = int.from_bytes(attributed_body[pos + 1 : pos + 3], "big"), pos + 4
    else:
        return None
    payload = attributed_body[start : start + length]
    try:
        cleaned = payload.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    return cleaned or None


def read_imessages(contact: str, limit: int = _MAX_IMESSAGE_RESULTS) -> str:
    """Read recent iMessage/SMS history with one contact. Read-only,
    ungated (matches this project's standing rule that reads never need
    confirmation). Resolves `contact` via Contacts.app first if it isn't
    already a phone number or email.

    Some messages may show as "[could not be read]" — this project's own
    accepted limitation of reading Messages' internal database directly
    (see this module's own docstring); most real messages extract fine,
    but it isn't guaranteed for every message.

    Args:
        contact: A contact's name (looked up in Contacts.app), or a phone
            number/email exactly as it appears in Messages.app.
        limit: Maximum number of most-recent messages to return (default 20).
    """
    if not _CHAT_DB_PATH.is_file():
        return "Error: no Messages history found on this Mac (chat.db does not exist)."

    identifier = _resolve_chat_identifier(contact)
    if identifier is None:
        return f"Error: could not find a phone number or email for '{contact}' in Contacts."

    try:
        conn = sqlite3.connect(f"file:{_CHAT_DB_PATH}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return f"Error: could not open Messages history: {exc}"

    try:
        rows = conn.execute(
            """
            SELECT message.date, message.is_from_me, message.text, message.attributedBody
            FROM message
            JOIN chat_message_join ON message.ROWID = chat_message_join.message_id
            JOIN chat ON chat.ROWID = chat_message_join.chat_id
            WHERE chat.chat_identifier = ?
            ORDER BY message.date DESC
            LIMIT ?
            """,
            (identifier, max(1, min(limit, 100))),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        return (
            "Error: could not read Messages history — this needs Full Disk "
            "Access (System Settings > Privacy & Security > Full Disk Access) "
            f"for whatever process is running this backend. ({exc})"
        )
    finally:
        conn.close()

    if not rows:
        return f"No messages found with '{contact}' ({identifier})."

    lines = []
    for date_raw, is_from_me, text, attributed_body in reversed(rows):
        when = datetime.fromtimestamp(date_raw / 1_000_000_000 + _APPLE_EPOCH_OFFSET_SECONDS)
        who = "You" if is_from_me else contact
        content = _extract_message_text(text, attributed_body) or "[could not be read]"
        lines.append(f"[{when:%Y-%m-%d %H:%M}] {who}: {content}")
    return "\n".join(lines)


# --- WhatsApp (compose-draft only) — Phase 22 -------------------------------


def compose_whatsapp(phone: str, message: str) -> str:
    """Open a pre-filled WhatsApp compose draft on this Mac (WhatsApp
    Desktop) via WhatsApp's own `whatsapp://send` URL scheme — the user
    must tap Send themselves inside WhatsApp; nothing here can complete
    the send. Ungated (same reasoning as open_url_in_brave): there is no
    autonomous-send code path to gate. No reading capability exists.

    Args:
        phone: Recipient's phone number in international format, digits
            only, no leading '+', spaces, or dashes (e.g. "15551234567").
        message: The message text to pre-fill into the compose draft.
    """
    url = "whatsapp://send?phone=" + phone + "&text=" + urllib.parse.quote(message)
    try:
        result = subprocess.run(
            ["open", url],
            shell=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {_TIMEOUT_SECONDS}s"

    if result.returncode != 0:
        return f"Error: could not open WhatsApp: {result.stderr.strip()}"
    return f"Opened a WhatsApp compose draft to {phone} — not sent, user must tap Send"


TOOLS = [
    open_app,
    music_play,
    music_pause,
    music_next_track,
    music_previous_track,
    music_now_playing,
    music_play_song,
    music_play_playlist,
    reminders_list,
    reminders_create,
    notes_list,
    notes_create,
    photos_search,
    contacts_search,
    calendar_list_events,
    calendar_create_event,
    calendar_update_event,
    calendar_delete_event,
    open_url_in_brave,
    create_shortcut,
    run_shortcut,
    send_imessage,
    read_imessages,
    compose_whatsapp,
]


# --- registration -----------------------------------------------------------


def _threaded(fn):
    """Run a blocking tool (osascript, sqlite) in a worker thread so it cannot stall the tool server.
    ``functools.wraps`` keeps the signature and docstring MCP builds the tool schema from."""

    @functools.wraps(fn)
    async def run(*args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    return run


def register(server, ctx) -> None:
    for fn in TOOLS:
        server.tool()(_threaded(fn))

    @server.tool()
    async def photos_export(item_id: str, filename: str = "") -> str:
        """Export a Photos.app item (an id from photos_search) into the Media Library and return its
        path, so it can be viewed or attached to other work.

        Args:
            item_id: A Photos item id, from photos_search's output.
            filename: Optional name to save it as (e.g. "beach.jpg"); only the final path component is used.
        """
        name = Path(filename).name or "photo.jpg"
        with tempfile.TemporaryDirectory(prefix="oni-photos-") as tmp:
            target = Path(tmp) / name
            result = await asyncio.to_thread(_run_osascript, _PHOTOS_EXPORT_BY_ID, [item_id, str(target)])
            if result.startswith("Error:"):
                return result
            if not target.is_file():
                return f"Error: Photos exported nothing for item {item_id!r}."
            item = ctx.media.adopt("image", name, target, engine="photos", photos_item_id=item_id)
        return f"Exported to the Media Library: {item.path}"

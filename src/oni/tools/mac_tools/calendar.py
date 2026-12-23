"""Apple's Calendar app, NOT Google Calendar (that is ``google_tools``).

A date goes in and comes out as numbers (year, month, day, seconds since midnight), never as text that AppleScript would read
by the Mac's language. An update or a delete reads the event back first: an id alone tells nobody what is about to change.
"""

from __future__ import annotations

from zoneinfo import ZoneInfoNotFoundError

from oni.tools.mac_tools.commands import iso_datetime_argv, run_osascript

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


def calendar_event_has_guests(event_id: str) -> bool | None:
    """Return whether a current event has attendees; an unreadable event is unknown."""
    raw = run_osascript("""
on run argv
    set theId to item 1 of argv
    tell application "Calendar"
        repeat with cal in calendars
            set theEvents to (every event of cal whose id is theId)
            if (count of theEvents) > 0 then
                return count of attendees of item 1 of theEvents
            end if
        end repeat
    end tell
    return "NOTFOUND"
end run
""", [event_id], empty_ok=True)
    try:
        return int(raw) > 0
    except (ValueError, TypeError):
        return None


def _calendar_get_event(event_id: str) -> dict | None:
    """Read back an event's REAL current content by id. Returns None if the
    event can't be found or the response can't be parsed; callers must then
    refuse to proceed rather than guess."""
    raw = run_osascript(_CALENDAR_GET_EVENT, [event_id], empty_ok=True)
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


# Calendar hands out a repeating event once, on its first date. Without a word about it, a day with a weekly class looked free
REPEATS = "(Repeating events are listed on their first date only: later dates are missing here, so do not call a day free on this alone.)"


def _format_calendar_events(raw: str) -> str:
    lines = [line for line in raw.split("\n") if line.strip()]
    if not lines:
        return f"No events found in that range.\n{REPEATS}"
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
    return "\n".join([*formatted, REPEATS])


def calendar_list_events(days_ahead: int = 7, calendar_name: str = "") -> str:
    """List upcoming events on Apple Calendar (Calendar.app — the local/
    iCloud/Exchange calendars on this Mac, NOT Google Calendar; use the
    life-admin specialist's tools for Google Calendar).

    Args:
        days_ahead: How many days forward from now to look (default 7).
        calendar_name: Restrict to one calendar by its exact name, or empty
            for all calendars.
    """
    raw = run_osascript(_CALENDAR_LIST_EVENTS, [str(days_ahead), calendar_name], empty_ok=True)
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
    Calendar).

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
        start_components = iso_datetime_argv(start, timezone)
        end_components = iso_datetime_argv(end, timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        return f"Error: could not parse start/end/timezone: {exc}"

    result = run_osascript(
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
    calendar_list_events). Changes to events with attendees ask for approval. Only pass the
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
        start_components = iso_datetime_argv(start, zone) if start is not None else current["start_components"]
        end_components = iso_datetime_argv(end, zone) if end is not None else current["end_components"]
    except (ValueError, ZoneInfoNotFoundError) as exc:
        return f"Error: could not parse start/end/timezone: {exc}"

    result = run_osascript(
        _CALENDAR_UPDATE_EVENT,
        [event_id, final_title, final_location, final_notes, *start_components, *end_components],
    )
    if result.startswith("Error:"):
        return result
    if result == "NOTFOUND":
        return f"Error: event {event_id!r} no longer exists."
    return f"Updated event '{final_title}' (id={event_id})"


def calendar_delete_event(event_id: str) -> str:
    """Delete an existing Apple Calendar event by id (from calendar_list_events).
    Deleting an event with attendees may notify them and needs approval.

    Args:
        event_id: Id of the event to delete (from calendar_list_events).
    """
    current = _calendar_get_event(event_id)
    if current is None:
        return f"Error: could not find event {event_id!r}."

    result = run_osascript(_CALENDAR_DELETE_EVENT, [event_id])
    if result.startswith("Error:"):
        return result
    if result == "NOTFOUND":
        return f"Error: event {event_id!r} no longer exists."
    return f"Deleted event '{current['title']}' (id={event_id})"

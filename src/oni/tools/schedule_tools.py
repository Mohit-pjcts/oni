"""The dashboard Calendar's tools: Oni reads and edits the same schedule Mohit sees in the Calendar tab.

The schedule is the Vault's timetable, tutorial and deadline notes, plus a "Calendar - Added Events" note that holds
everything added from here (:mod:`oni.calendar_store`). Oni's edits and Mohit's manual edits in the tab go through the
same validated functions into the same note, so neither can drift from the other. Ungated like the board: it is a
local, reversible note in the Vault, not an outside calendar (Apple and Google Calendar keep their own tools and
their own approvals).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mcp.server.mcpserver import MCPServer

from oni import calendar_store
from oni.calendar_store import CalendarEditError, CalendarEvent
from oni.media import current_space
from oni.tools.context import ToolContext

DEFAULT_DAYS = 14
MAX_LINES = 80


def line(e: CalendarEvent) -> str:
    when = e.date if not e.end_date or e.end_date == e.date else f"{e.date}..{e.end_date}"
    if e.start_time:
        when += f" {e.start_time}" + (f"-{e.end_time}" if e.end_time else "")
    extra = ", ".join(x for x in (e.course, e.location, f"weight {e.weight}" if e.weight else "", "time/room TBC" if e.tbc else "") if x)
    return f"[{e.id}] {when} · {e.kind} · {e.title}" + (f" ({extra})" if extra else "")


def clean(fields: dict[str, Any]) -> dict[str, Any]:
    """Drop arguments the model left unset so an edit changes only what it named."""
    return {k: v for k, v in fields.items() if v is not None}


def register(server: MCPServer, ctx: ToolContext) -> None:
    @server.tool()
    def schedule_list(days: int = DEFAULT_DAYS, start: str = "", course: str = "") -> str:
        """List events on Mohit's dashboard Calendar (his classes, tutorials, exams, deadlines and study blocks from the
        Vault, plus anything added here), oldest first. `days` is how far ahead to look from `start` (default today).
        `course` filters by course code. Each line starts with the event id you need to update or delete it. This is NOT
        Apple Calendar or Google Calendar."""
        try:
            first = date.fromisoformat(start) if start else date.today()
        except ValueError:
            return f"Error: start must be YYYY-MM-DD, got {start!r}."
        last = first + timedelta(days=max(1, min(days, 366)))
        events = [e for e in calendar_store.load_calendar().events
                  if first.isoformat() <= (e.end_date or e.date) and e.date <= last.isoformat()
                  and (not course or course.lower() in e.course.lower())]
        events.sort(key=lambda e: (e.date, e.start_time or ""))
        if not events:
            return f"Nothing on the calendar from {first} to {last}."
        shown = [line(e) for e in events[:MAX_LINES]]
        more = f"\n… {len(events) - MAX_LINES} more: narrow `days` or `course`." if len(events) > MAX_LINES else ""
        return "\n".join(shown) + more

    @server.tool()
    def schedule_add(title: str, date: str, kind: str = "deadline", course: str = "", start_time: str = "", end_time: str = "",
                     end_date: str = "", location: str = "", weight: str = "") -> str:
        """Add an event to Mohit's dashboard Calendar. `date` is YYYY-MM-DD; `kind` is class, tutorial, study, exam or
        deadline; times are 24h HH:MM in Hong Kong time. `end_date` makes it a multi-day window."""
        try:
            # In a Space turn an untagged event is tagged with the Space (a course Space's id is the course code).
            fields = {"title": title, "date": date, "kind": kind, "course": course or current_space() or "", "start_time": start_time or None,
                      "end_time": end_time or None, "end_date": end_date or None, "location": location or None,
                      "weight": weight or None}
            return "Added " + line(calendar_store.add_events([fields])[0])
        except CalendarEditError as e:
            return f"Error: {e}"

    @server.tool()
    def schedule_update(event_id: str, title: str | None = None, date: str | None = None, kind: str | None = None,
                        course: str | None = None, start_time: str | None = None, end_time: str | None = None,
                        end_date: str | None = None, location: str | None = None, weight: str | None = None) -> str:
        """Change an event on the dashboard Calendar. `event_id` is the id at the start of a `schedule_list` line. Pass
        only the fields that change; an empty string clears a time, location or weight."""
        changes = clean({"title": title, "date": date, "kind": kind, "course": course, "start_time": start_time,
                         "end_time": end_time, "end_date": end_date, "location": location, "weight": weight})
        changes = {k: (None if v == "" and k in ("start_time", "end_time", "end_date", "location", "weight") else v) for k, v in changes.items()}
        try:
            return "Updated " + line(calendar_store.update_event(event_id, changes))
        except CalendarEditError as e:
            return f"Error: {e}"

    @server.tool()
    def schedule_delete(event_id: str) -> str:
        """Remove an event from the dashboard Calendar (an event Mohit added is deleted; one that comes from a Vault
        note is hidden, and the note itself is untouched). `event_id` is from `schedule_list`."""
        try:
            return "Removed " + line(calendar_store.delete_event(event_id))
        except CalendarEditError as e:
            return f"Error: {e}"

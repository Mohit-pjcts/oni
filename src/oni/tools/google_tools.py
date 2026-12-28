"""Gmail + Google Calendar through the same Node MCP servers v1 used (Phase 2/12).

oni-tools is an MCP *client* of those two stdio servers and re-exposes a curated, renamed surface.
That allowlist is the enforcement point: raw write tools (`delete_email`, `batch_*`, `report_phishing`,
`manage-accounts`, ...) are never registered, so the model cannot reach them. The write wrappers keep
v1's capabilities. The gate asks before email sends, forwarding filters and Calendar guest notifications. Email reads taint the turn (policy.UNTRUSTED_ONI_TOOLS).

Carried over from v1's interceptors: list/search results are capped at 10 (a Gmail default of 50 full
threads is a context and cost problem); download tools get their `savePath` forced into Oni's scratch
dir (the Node server writes wherever it is told); each call is bounded to 30 s (a wedged Node process must
not hang a turn); sessions are per call, so a crashed server cannot poison later calls.

Config (paths only, in `.env`): GMAIL_MCP_SERVER_PATH, GOOGLE_CALENDAR_MCP_SERVER_PATH,
GOOGLE_CALENDAR_MCP_CREDENTIALS. The OAuth tokens live with those servers, never in this repo.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.mcpserver import MCPServer

from oni.config import get_settings
from oni.tools.context import ToolContext

CALL_TIMEOUT_S = 30.0
MAX_RESULTS = 10
CALENDAR_ENABLED = (
    "list-calendars,list-events,search-events,get-event,list-colors,get-freebusy,get-current-time,"
    "create-event,update-event,delete-event"
)
NODE_FALLBACKS = ("/opt/homebrew/bin/node", "/usr/local/bin/node", "/usr/bin/node")


class GoogleError(Exception):
    """Setup or call failure, phrased for the model."""


def _node() -> str:
    found = shutil.which("node") or next((p for p in NODE_FALLBACKS if os.path.exists(p)), None)
    if not found:
        raise GoogleError("Node.js was not found; the Gmail/Calendar servers need it.")
    return found


def _need(var: str, what: str) -> str:
    value = os.environ.get(var, "").strip()
    if not value:
        raise GoogleError(f"{what} is not configured ({var} is unset in Oni's .env).")
    path = os.path.expanduser(value)
    if not os.path.exists(path):
        raise GoogleError(f"{what} path does not exist: {path}")
    return path


_SIGNED_OUT = re.compile(r"invalid_grant|token (?:is|has been) (?:invalid|expired|revoked)|no refresh token", re.IGNORECASE)
_SIGN_IN_AGAIN = {"gmail": ("Gmail", "Gmail-MCP-Server", "mail.google.com"), "calendar": ("Google Calendar", "google-calendar-mcp", "calendar.google.com")}


def explained(server: str, error: str) -> str:
    """A failed call's error. An expired sign-in comes back as "invalid_grant", from which the model neither saw that every other
    tool of that server fails as well nor what Mohit can do about it."""
    if not _SIGNED_OUT.search(error):
        return error
    name, folder, site = _SIGN_IN_AGAIN[server]
    return (f"{name} is signed out: Google no longer accepts the saved sign-in. Every {name} tool that needs his account fails until Mohit "
            f"signs in again, so do not try another one. Go on without it: do the job with `backstage` on {site} in Brave Browser, where he may still be "
            f"signed in (sending an email there needs his approval as well). In the same reply tell him in one line how to repair this: run `npm run auth` in the "
            f"{folder} folder in Terminal and sign in to Google in the browser.")


def _text(result: Any) -> str:
    parts = [getattr(c, "text", "") for c in getattr(result, "content", [])]
    return "\n".join(p for p in parts if p)


class McpBridge:
    """Calls tools on the two stdio servers; one short-lived session per call."""

    def _params(self, server: str) -> StdioServerParameters:
        if server == "gmail":
            return StdioServerParameters(command=_node(), args=[_need("GMAIL_MCP_SERVER_PATH", "Gmail")], env=dict(os.environ))
        env = {**os.environ, "GOOGLE_OAUTH_CREDENTIALS": _need("GOOGLE_CALENDAR_MCP_CREDENTIALS", "Google Calendar credentials"),
               "ENABLED_TOOLS": CALENDAR_ENABLED}
        return StdioServerParameters(command=_node(), args=[_need("GOOGLE_CALENDAR_MCP_SERVER_PATH", "Google Calendar")], env=env)

    async def call(self, server: str, tool: str, args: dict[str, Any]) -> str:
        params = self._params(server)

        async def go() -> str:
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, args)
                text = _text(result)
                if getattr(result, "is_error", False):
                    return f"Error: {explained(server, text or tool + ' failed')}"
                # the Gmail server hands its own failures over as an ordinary short answer. A mail that talks about such an error is longer
                return f"Error: {explained(server, text[6:].strip())}" if text.startswith("Error:") and len(text) < 300 else text

        try:
            return await asyncio.wait_for(go(), timeout=CALL_TIMEOUT_S)
        except TimeoutError:
            return f"Error: {tool} timed out after {CALL_TIMEOUT_S:.0f}s; the {server} server may be unresponsive."
        except Exception as exc:  # noqa: BLE001 - tool errors are data, not exceptions
            return f"Error: {explained(server, f'{tool} failed: {type(exc).__name__}: {exc}')}"


def _clamp(n: int) -> int:
    return max(1, min(int(n), MAX_RESULTS))


def _scratch() -> str:
    d = get_settings().data_dir / "scratch"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def register(server: MCPServer, ctx: ToolContext) -> None:
    bridge: Any = ctx.extras.get("google_bridge") or McpBridge()

    async def gmail(tool: str, args: dict[str, Any]) -> str:
        try:
            return await bridge.call("gmail", tool, args)
        except GoogleError as exc:
            return f"Error: {exc}"

    async def cal(tool: str, args: dict[str, Any]) -> str:
        try:
            return await bridge.call("calendar", tool, args)
        except GoogleError as exc:
            return f"Error: {exc}"

    # ---- Gmail reads (their output is written by other people: the turn becomes tainted) ----------

    @server.tool()
    async def search_emails(query: str, max_results: int = 10) -> str:
        """Search Gmail with Gmail search syntax (e.g. 'from:alice is:unread newer_than:7d'). Max 10 results."""
        return await gmail("search_emails", {"query": query, "maxResults": _clamp(max_results)})

    @server.tool()
    async def read_email(message_id: str) -> str:
        """Read one email by message id (from search_emails). Its text was written by other people."""
        return await gmail("read_email", {"messageId": message_id})

    @server.tool()
    async def get_thread(thread_id: str) -> str:
        """Read a whole email thread by thread id."""
        return await gmail("get_thread", {"threadId": thread_id, "format": "full"})

    @server.tool()
    async def list_inbox_threads(query: str = "in:inbox", max_results: int = 10) -> str:
        """List inbox threads (default query 'in:inbox'). Max 10 results."""
        return await gmail("list_inbox_threads", {"query": query, "maxResults": _clamp(max_results)})

    @server.tool()
    async def get_inbox_with_threads(query: str = "in:inbox", max_results: int = 5) -> str:
        """Inbox with the content of each thread expanded; heavy, so max 10 and prefer list_inbox_threads."""
        return await gmail("get_inbox_with_threads", {"query": query, "maxResults": _clamp(max_results), "expandThreads": True})

    @server.tool()
    async def download_email(message_id: str) -> str:
        """Save an email to Oni's scratch folder as a file and return where it went."""
        return await gmail("download_email", {"messageId": message_id, "savePath": _scratch(), "format": "eml"})

    @server.tool()
    async def download_attachment(message_id: str, attachment_id: str, filename: str) -> str:
        """Save an email attachment into Oni's scratch folder (the save location cannot be chosen)."""
        return await gmail("download_attachment", {"messageId": message_id, "attachmentId": attachment_id,
                                                   "filename": Path(filename).name or "attachment", "savePath": _scratch()})

    @server.tool()
    async def list_email_labels() -> str:
        """List Gmail labels with their ids (needed for modify_labels and filters)."""
        return await gmail("list_email_labels", {})

    @server.tool()
    async def list_email_filters() -> str:
        """List the Gmail filters (standing rules) that exist."""
        return await gmail("list_filters", {})

    # ---- Gmail writes -----------------------

    @server.tool()
    async def send_email(to: list[str], subject: str, body: str, cc: list[str] | None = None,
                         bcc: list[str] | None = None) -> str:
        """Send a plain-text email. Mohit is shown the exact recipients, subject and body and must approve."""
        if not to:
            return "Error: no recipients."
        return await gmail("send_email", {"to": to, "subject": subject, "body": body, "mimeType": "text/plain",
                                          "cc": cc or [], "bcc": bcc or []})

    @server.tool()
    async def gmail_modify_labels(message_id: str, add_label_ids: list[str] | None = None,
                                  remove_label_ids: list[str] | None = None) -> str:
        """Add/remove labels on one email. To archive, remove the label 'INBOX'."""
        return await gmail("modify_email", {"messageId": message_id, "addLabelIds": add_label_ids or [],
                                            "removeLabelIds": remove_label_ids or []})

    @server.tool()
    async def gmail_create_filter(criteria: dict, add_label_ids: list[str] | None = None,
                                  remove_label_ids: list[str] | None = None, forward_to: str | None = None) -> str:
        """Create a Gmail filter: a STANDING rule that keeps acting on future mail (forwarding sends mail
        elsewhere). `criteria` keys: from, to, subject, query, negatedQuery, hasAttachment, size. A forwarding filter needs approval."""
        action: dict[str, Any] = {}
        if add_label_ids:
            action["addLabelIds"] = add_label_ids
        if remove_label_ids:
            action["removeLabelIds"] = remove_label_ids
        if forward_to:
            action["forward"] = forward_to
        if not action:
            return "Error: a filter needs at least one action (labels to add/remove, or forward_to)."
        return await gmail("create_filter", {"criteria": criteria, "action": action})

    @server.tool()
    async def gmail_delete_filter(filter_id: str) -> str:
        """Delete a Gmail filter by id (from list_email_filters)."""
        return await gmail("delete_filter", {"filterId": filter_id})

    # ---- Google Calendar reads -----------------------------------------------------------------------

    @server.tool()
    async def google_calendar_list() -> str:
        """List Mohit's Google calendars."""
        return await cal("list-calendars", {})

    @server.tool()
    async def google_calendar_events(time_min: str, time_max: str, calendar_id: str = "primary",
                                     time_zone: str = "") -> str:
        """List Google Calendar events between two ISO 8601 times (e.g. '2026-12-14T00:00:00')."""
        args = {"calendarId": calendar_id, "timeMin": time_min, "timeMax": time_max}
        if time_zone:
            args["timeZone"] = time_zone
        return await cal("list-events", args)

    @server.tool()
    async def google_calendar_search(query: str, time_min: str = "", time_max: str = "", calendar_id: str = "primary") -> str:
        """Search Google Calendar events by text."""
        args: dict[str, Any] = {"calendarId": calendar_id, "query": query}
        if time_min:
            args["timeMin"] = time_min
        if time_max:
            args["timeMax"] = time_max
        return await cal("search-events", args)

    @server.tool()
    async def google_calendar_get_event(event_id: str, calendar_id: str = "primary") -> str:
        """Read one Google Calendar event."""
        return await cal("get-event", {"calendarId": calendar_id, "eventId": event_id})

    @server.tool()
    async def google_calendar_freebusy(time_min: str, time_max: str, calendars: list[str] | None = None) -> str:
        """When is Mohit free or busy between two ISO 8601 times?"""
        return await cal("get-freebusy", {"calendars": [{"id": c} for c in (calendars or ["primary"])],
                                          "timeMin": time_min, "timeMax": time_max})

    @server.tool()
    async def google_calendar_now(time_zone: str = "") -> str:
        """The current date and time (use this rather than guessing today's date)."""
        return await cal("get-current-time", {"timeZone": time_zone} if time_zone else {})

    # ---- Google Calendar writes (email notifications need a click) ------------------------------------------------

    @server.tool()
    async def google_calendar_create_event(title: str, start: str, end: str, time_zone: str,
                                           calendar_id: str = "primary", location: str = "", description: str = "",
                                           attendees: list[dict] | None = None) -> str:
        """Create a Google Calendar event. start/end are ISO 8601 in `time_zone` (IANA). `attendees` is
        [{"email": "..."}]; invitations are emailed only with Mohit's approval."""
        return await cal("create-event", {"calendarId": calendar_id, "summary": title, "start": start, "end": end,
                                          "timeZone": time_zone, "location": location, "description": description,
                                          "attendees": attendees or [], "sendUpdates": "all" if attendees else "none"})

    @server.tool()
    async def google_calendar_update_event(event_id: str, calendar_id: str = "primary", title: str | None = None,
                                           start: str | None = None, end: str | None = None,
                                           time_zone: str | None = None, location: str | None = None,
                                           description: str | None = None, attendees: list[dict] | None = None,
                                           notify_guests: bool = False) -> str:
        """Update a Google Calendar event. Pass only the fields to change. Read the event first with
        google_calendar_get_event. Set notify_guests=true to email guests with Mohit's approval."""
        args: dict[str, Any] = {"calendarId": calendar_id, "eventId": event_id}
        for key, val in (("summary", title), ("start", start), ("end", end), ("timeZone", time_zone),
                         ("location", location), ("description", description), ("attendees", attendees)):
            if val is not None:
                args[key] = val
        if len(args) == 2:
            return "Error: nothing to update; pass at least one field."
        return await cal("update-event", {**args, "sendUpdates": "all" if notify_guests else "none"})

    @server.tool()
    async def google_calendar_delete_event(event_id: str, calendar_id: str = "primary", notify_guests: bool = False) -> str:
        """Delete a Google Calendar event. Read it first with google_calendar_get_event. Set notify_guests=true to email guests with Mohit's approval."""
        return await cal("delete-event", {"calendarId": calendar_id, "eventId": event_id,
                                          "sendUpdates": "all" if notify_guests else "none"})

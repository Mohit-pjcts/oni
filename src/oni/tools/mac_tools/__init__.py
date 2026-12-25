"""Mac-native control tools: one module for each app, and :mod:`~oni.tools.mac_tools.commands`, which runs them all.

Every action is a fixed AppleScript, or an ``open``/``shortcuts`` CLI call, run as an argv list with ``shell=False``.
Model-supplied data (a reminder title, a shortcut name) is passed as osascript's own positional ``argv``, never interpolated
into script source.

Approval is handled by ``oni.policy``: changes to Calendar events with guests may email them and therefore ask.
Other Mac actions run freely. WhatsApp composition opens a pre-filled draft.

UNVERIFIED against the live apps unless noted in STEPS.md: Messages/Photos/Contacts need a one-time macOS Automation click.
"""

from __future__ import annotations

import asyncio
import functools

from oni.tools.mac_tools import photos
from oni.tools.mac_tools.apps import create_shortcut, open_app, open_url_in_brave, run_shortcut
from oni.tools.mac_tools.calendar import (
    calendar_create_event,
    calendar_delete_event,
    calendar_list_events,
    calendar_update_event,
)
from oni.tools.mac_tools.contacts import contacts_search
from oni.tools.mac_tools.messages import compose_whatsapp, read_imessages, send_imessage
from oni.tools.mac_tools.music import (
    music_next_track,
    music_now_playing,
    music_pause,
    music_play,
    music_play_playlist,
    music_play_song,
    music_previous_track,
)
from oni.tools.mac_tools.notes import notes_create, notes_list, notes_read
from oni.tools.mac_tools.photos import photos_search
from oni.tools.mac_tools.reminders import reminders_create, reminders_list
from oni.tools.mac_tools.windows import (
    click_video,
    close_tab,
    close_window,
    double_click_video,
    show_tab,
)

# In the order the model sees them.
TOOLS = [
    open_app,
    close_window,
    close_tab,
    show_tab,
    double_click_video,
    click_video,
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
    notes_read,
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
    photos.register_export(server, ctx)

"""Apple's Notes app: list the titles, create a note. (Oni's own notes are the Vault, not these.)"""

from __future__ import annotations

from oni.tools.mac_tools.commands import run_osascript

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
    return run_osascript(_NOTES_LIST, empty_ok=True) or "There are no notes in Notes.app."


def notes_create(title: str, body: str = "") -> str:
    """Create a new note.

    Args:
        title: The note's title.
        body: Optional note body text.
    """
    return run_osascript(_NOTES_CREATE, [title, body])

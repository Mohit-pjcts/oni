"""Apple's Notes app: list the titles, read one, create one. (Oni's own notes are the Vault, not these.)"""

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

# A shared note can hold what somebody else wrote. Oni treats Notes as Mohit's own words, so such a note is not read at all.
_NOTES_READ = """
on run argv
    set theTitle to item 1 of argv
    tell application "Notes"
        set found to (every note whose name is theTitle)
        if (count of found) is 0 then set found to (every note whose name contains theTitle)
        if (count of found) is 0 then return "NONE"
        if (count of found) > 1 then
            set output to "MANY"
            repeat with n in found
                set output to output & linefeed & (name of n)
            end repeat
            return output
        end if
        set n to item 1 of found
        if shared of n then return "SHARED"
        if password protected of n then return "LOCKED"
        return "NOTE" & linefeed & (plaintext of n)
    end tell
end run
"""
MOST_CHARS = 20_000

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


def notes_read(title: str) -> str:
    """Read one note from Notes.app as plain text.

    Args:
        title: The note's title from notes_list, or a part of it that fits only one note.
    """
    if not title.strip():
        return "Error: give the title of the note (notes_list shows them)."
    out = run_osascript(_NOTES_READ, [title.strip()])
    kind, _, text = out.partition("\n")
    if kind == "NOTE":
        return text[:MOST_CHARS] + (f"\n(Cut here: {len(text) - MOST_CHARS} more characters.)" if len(text) > MOST_CHARS else "") or "The note is empty."
    if kind == "MANY":
        return f"Error: more than one note fits {title!r}: {'; '.join(text.splitlines()[:20])}. Give the whole title; two notes of the same title cannot be told apart here."
    return {"NONE": f"Error: no note has {title!r} in its title.", "LOCKED": "Error: that note is locked with a password; only Mohit can open it.",
            "SHARED": "Error: that note is shared with other people, so Oni does not read it."}.get(kind, out)


def notes_create(title: str, body: str = "") -> str:
    """Create a new note.

    Args:
        title: The note's title.
        body: Optional note body text.
    """
    return run_osascript(_NOTES_CREATE, [title, body])

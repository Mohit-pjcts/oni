"""Apple's Contacts app: find somebody's phone number by name. Read-only.

For people the Vault does not know. UNVERIFIED against the real app: the first call opens macOS's Automation question,
which needs Mohit's own click.
"""

from __future__ import annotations

from oni.tools.mac_tools.commands import run_osascript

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
        query: Name (or substring) to search for, e.g. "Tobias".
    """
    return run_osascript(_CONTACTS_SEARCH, [query], empty_ok=True)

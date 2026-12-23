"""Apple's Contacts app: find somebody's phone number or email address by name. Read-only.

For people the Vault does not know. UNVERIFIED against the real app: the first call opens macOS's Automation question,
which needs Mohit's own click.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from oni.tools.mac_tools.commands import run_osascript

_CONTACTS_SEARCH = """
on run argv
    set theQuery to item 1 of argv
    tell application "Contacts"
        set matchedPeople to (every person whose name contains theQuery)
        set output to ""
        set cnt to 0
        repeat with p in matchedPeople
            if cnt > 10 then exit repeat -- one more than is shown, to know that there are more
            set phoneList to ""
            repeat with ph in phones of p
                if phoneList is not "" then set phoneList to phoneList & ";"
                set phoneList to phoneList & (label of ph) & ":" & (value of ph)
            end repeat
            set mailList to ""
            repeat with em in emails of p
                if mailList is not "" then set mailList to mailList & ";"
                set mailList to mailList & (value of em)
            end repeat
            set output to output & (name of p) & "|" & phoneList & "|" & mailList & "\n"
            set cnt to cnt + 1
        end repeat
        return output
    end tell
end run
"""


MOST_SHOWN = 10
_LABEL = re.compile(r"^_\$!<(.*?)>!\$_")  # how Contacts hands out its own labels: _$!<Mobile>!$_


@dataclass(frozen=True)
class Person:
    name: str
    phones: tuple[str, ...] = ()  # "label:number", as Contacts holds them
    emails: tuple[str, ...] = ()

    def reached_at(self) -> list[str]:
        return [p.partition(":")[2].strip() or p for p in self.phones] + list(self.emails)


def people(query: str) -> list[Person] | str:
    """Everybody whose name holds ``query`` (one more than MOST_SHOWN at most), or the error."""
    raw = run_osascript(_CONTACTS_SEARCH, [query], empty_ok=True)
    if raw.startswith("Error:"):
        return raw
    found = []
    for line in raw.splitlines():
        name, phones, emails = [*line.split("|"), "", ""][:3]
        if name.strip():
            found.append(Person(name.strip(), tuple(_LABEL.sub(r"\1", p) for p in phones.split(";") if p), tuple(e for e in emails.split(";") if e)))
    return found


def contacts_search(query: str) -> str:
    """Search Contacts.app by name. Read-only; lists up to 10 matching
    people with their saved phone numbers and email addresses. Use this only when
    a name isn't already in the Vault — check what you already know
    first, since this is a slower, less certain source than a saved fact.

    Args:
        query: Name (or substring) to search for, e.g. "Tobias".
    """
    found = people(query)
    if isinstance(found, str):
        return found
    if not found:
        return f"Nobody in Contacts has a name with {query!r} in it. Try a shorter part of the name."
    lines = ["|".join(filter(None, (p.name, ";".join(p.phones) or "no number saved", ";".join(p.emails)))) for p in found[:MOST_SHOWN]]
    return "\n".join(lines) + (f"\n(More than {MOST_SHOWN} match: give more of the name.)" if len(found) > MOST_SHOWN else "")

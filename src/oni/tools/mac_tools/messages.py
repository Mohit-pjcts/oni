"""iMessage (send, and read the history) and WhatsApp (a draft only).

Sending goes through Messages' AppleScript, which cannot read past messages. ``read_imessages`` therefore reads
``~/Library/Messages/chat.db`` itself, and its output taints the turn. That has two costs: it needs Full Disk Access, unlike
every other tool in this package, and the database's layout is undocumented, so a macOS update may change it without notice.
It was checked against a real chat.db, not guessed from a schema.

The database is opened with ``mode=ro``, so SQLite itself makes a write impossible. It is in WAL mode, so reading beside a
running Messages is safe.
"""

from __future__ import annotations

import re
import sqlite3
import urllib.parse
from datetime import datetime
from pathlib import Path

from oni.tools.mac_tools.commands import open_with, run_osascript
from oni.tools.mac_tools.contacts import people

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
    """Send an iMessage via Messages.app. There is no way to read past
    message content with this tool — only sending is supported (see this
    module's own docstring for why).

    Args:
        recipient: Phone number or email address the recipient uses for
            iMessage, exactly as it would be typed into Messages.app.
        message: The message text to send.
    """
    return run_osascript(_IMESSAGE_SEND, [recipient, message])


_CHAT_DB_PATH = Path.home() / "Library" / "Messages" / "chat.db"
_MAX_IMESSAGE_RESULTS = 20
_NO_ACCESS = ("Error: could not read the Messages history. macOS lets only programs with Full Disk Access read it: Mohit can allow it "
              "for the program that runs Oni in System Settings > Privacy & Security > Full Disk Access.")

# Apple's own SQLite epoch for `message.date`/`chat_message_join.message_date`
# is nanoseconds since 2001-01-01, not the Unix epoch — confirmed live
# against real message timestamps, not assumed from documentation (Apple
# doesn't document this column at all).
_APPLE_EPOCH_OFFSET_SECONDS = 978_307_200

# A chat's `chat_identifier` IS the phone number/email directly for a 1:1
# conversation (confirmed live against real chat rows, e.g. "+15551234567")
# — no need to join through `handle` at all for the common case this tool
# supports (a single contact's conversation, not a group thread).
_PHONE_OR_EMAIL_RE = re.compile(r"^[+\d][\d\s().-]*$|^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _looks_like_contact_identifier(value: str) -> bool:
    return bool(_PHONE_OR_EMAIL_RE.match(value.strip()))


def _whom(contact: str) -> tuple[str, list[str]] | str:
    """Who is meant and where they can be reached, or an error. Never a guess between two people: the first match used to be
    read under the asked name, which is somebody else's conversation."""
    contact = contact.strip()
    if _looks_like_contact_identifier(contact):
        return contact, [contact]
    found = people(contact)
    if isinstance(found, str):
        return found
    if len(found) > 1:
        found = [p for p in found if p.name.casefold() == contact.casefold()] or found
    if not found:
        return f"Error: nobody in Contacts has a name with '{contact}' in it. Try a shorter part of the name, or the number."
    if len(found) > 1:
        return f"Error: more than one person matches '{contact}': {', '.join(p.name for p in found)}. Say which, by full name or number."
    if not (reached := found[0].reached_at()):
        return f"Error: Contacts has no phone number or email for {found[0].name}."
    return found[0].name, reached


def _same_line(saved: str, chat: str) -> int:
    """2: the same address or number however it is written, 1: the same number but for the country code, 0: another one."""
    if "@" in saved or "@" in chat:
        return 2 * (saved.casefold() == chat.casefold())
    a, b = (re.sub(r"\D", "", n).lstrip("0") for n in (saved, chat))
    if not a or not chat.startswith(("+", *"0123456789")):
        return 0
    if a == b:
        return 2
    short, long = sorted((a, b), key=len)
    return int(len(short) >= 8 and len(long) - len(short) <= 3 and long.endswith(short) and not (saved.startswith("+") and chat.startswith("+")))


def _chats_of(reached: list[str], chats: list[str]) -> list[str]:
    """The conversations with these numbers and addresses. A number saved without its country code counts only if one chat fits."""
    found: list[str] = []
    for saved in reached:
        same = [c for c in chats if _same_line(saved, c) == 2]
        near = {c for c in chats if _same_line(saved, c) == 1}
        found += same or (near if len(near) == 1 else ())
    return list(dict.fromkeys(found))


def _extract_message_text(text: str | None, attributed_body: bytes | None) -> str | None:
    """A message's text, or None when there is none to be had. Never a part of it.

    Most messages have no plain ``text``, only ``attributedBody``: an NSAttributedString in NSArchiver's old "typedstream" form.
    The text follows the first "NSString" class marker and a ``+``. Its length is one byte below 0x80, or 0x81 and two bytes, or
    0x82 and four, the lowest byte first (checked against NSArchiver itself, with texts of up to 70,000 characters). Reading one
    byte of the two cut every message over 255 bytes short without a word: 300 characters came out as 44.
    """
    if text:
        return text
    if not attributed_body:
        return None
    marker = attributed_body.find(b"NSString")
    plus = attributed_body.find(b"+", marker + 8, marker + 14)
    if marker < 0 or plus < 0 or plus + 1 >= len(attributed_body):
        return None
    first = attributed_body[plus + 1]
    wide = {0x81: 2, 0x82: 4}.get(first, 0)
    if first >= 0x80 and not wide:
        return None
    start = plus + 2 + wide
    length = int.from_bytes(attributed_body[plus + 2:start], "little") if wide else first
    payload = attributed_body[start:start + length]
    if len(payload) < length:
        return None
    try:
        return payload.decode("utf-8").strip() or None
    except UnicodeDecodeError:
        return None


def read_imessages(contact: str, limit: int = _MAX_IMESSAGE_RESULTS) -> str:
    """Read recent iMessage/SMS history with one contact. Read-only,
    ungated (matches this project's standing rule that reads never need
    confirmation). A name is looked up in Contacts.app; when several
    people match, they are named and nothing is read.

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

    whom = _whom(contact)
    if isinstance(whom, str):
        return whom
    name, reached = whom

    try:
        conn = sqlite3.connect(f"file:{_CHAT_DB_PATH}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return f"{_NO_ACCESS} ({exc})"

    try:
        chats = _chats_of(reached, [c for (c,) in conn.execute("SELECT DISTINCT chat_identifier FROM chat") if c])
        rows = conn.execute(
            f"""
            SELECT message.date, message.is_from_me, message.text, message.attributedBody
            FROM message
            JOIN chat_message_join ON message.ROWID = chat_message_join.message_id
            JOIN chat ON chat.ROWID = chat_message_join.chat_id
            WHERE chat.chat_identifier IN ({",".join("?" * len(chats))})
            ORDER BY message.date DESC
            LIMIT ?
            """,
            (*chats, max(1, min(limit, 100))),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        return f"{_NO_ACCESS} ({exc})"
    finally:
        conn.close()

    if not rows:
        return f"No messages found with {name} ({', '.join(reached)}). Group chats are not searched."

    lines = []
    for date_raw, is_from_me, text, attributed_body in reversed(rows):
        when = datetime.fromtimestamp(date_raw / 1_000_000_000 + _APPLE_EPOCH_OFFSET_SECONDS)
        who = "You" if is_from_me else name
        content = (_extract_message_text(text, attributed_body) or "[could not be read]").replace("\ufffc", "[attachment]")
        lines.append(f"[{when:%Y-%m-%d %H:%M}] {who}: {content}")
    return "\n".join(lines)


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
    return open_with(
        url,
        opened=f"Opened a WhatsApp compose draft to {phone} — not sent, user must tap Send",
        failed="could not open WhatsApp",
    )

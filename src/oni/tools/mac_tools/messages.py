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
from oni.tools.mac_tools.contacts import contacts_search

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
    return run_osascript(_IMESSAGE_SEND, [recipient, message])


_CHAT_DB_PATH = Path.home() / "Library" / "Messages" / "chat.db"
_MAX_IMESSAGE_RESULTS = 20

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


def _resolve_chat_identifier(contact: str) -> str | None:
    """Returns a phone number/email suitable for `chat.chat_identifier`, or
    None if `contact` isn't already one and Contacts.app has no match: the
    first number of the first "Name|label:number;label:number" line."""
    contact = contact.strip()
    if _looks_like_contact_identifier(contact):
        return contact
    raw = contacts_search(contact)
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

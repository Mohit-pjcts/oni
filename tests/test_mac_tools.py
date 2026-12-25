"""Ported from v1 tests/test_mac_tools.py. Guardrail *shape* only: argv-list execution, model values
never interpolated into AppleScript, numeric calendar date components, chat.db parsing. Gate tests were
dropped: gating is `oni.policy`'s job now (tests/test_policy.py). subprocess.run is faked, so none of
this needs macOS apps or Automation grants; the live-app verification lives in STEPS.md."""

import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from oni.tools import mac_tools
from oni.tools.mac_tools import calendar, commands, contacts, messages, music, photos, reminders


@contextmanager
def _capture_subprocess_calls(answers: dict[str, str] | None = None):
    """Record what would have been run instead of running it. Every call succeeds, with the answer given for its AppleScript
    or no output."""
    calls = []

    def fake_run(argv, **kwargs):
        if argv[0] != "/usr/bin/pgrep":  # "is the app running?": yes
            calls.append(argv)
        return SimpleNamespace(returncode=0, stdout=(answers or {}).get(argv[2] if len(argv) > 2 else "", ""), stderr="")

    with patch.object(subprocess, "run", fake_run):
        yield calls


def test_run_osascript_passes_args_as_separate_argv_not_interpolated() -> None:
    with _capture_subprocess_calls() as calls:
        malicious_title = '"; do shell script "rm -rf ~"; --'
        commands.run_osascript(reminders._REMINDERS_CREATE, ["", malicious_title, ""])

    assert len(calls) == 1
    argv = calls[0]
    # The script source is one fixed, hardcoded argument...
    assert argv[0:2] == ["osascript", "-e"]
    assert argv[2] == reminders._REMINDERS_CREATE
    # ...and the "malicious" value shows up as its own separate argv item,
    # verbatim, never concatenated into the script text itself.
    assert malicious_title in argv[3:]
    assert malicious_title not in argv[2]


def test_an_app_that_is_not_running_is_started_hidden_before_its_script_runs_once() -> None:
    calls, running = [], []

    def fake_run(argv, **kwargs):
        calls.append(argv[0].rsplit("/", 1)[-1])
        if argv[0] == "/usr/bin/open":
            assert argv[1:] == ["-g", "-j", "-a", "Calendar"]  # behind everything and hidden
            running.append(True)
        return SimpleNamespace(returncode=0 if running or "pgrep" not in argv[0] else 1, stdout="", stderr="")

    with patch.object(subprocess, "run", fake_run):
        calendar.calendar_list_events()
        assert calls == ["pgrep", "open", "pgrep", "osascript"]
        calls.clear()
        calendar.calendar_list_events()
    assert calls == ["pgrep", "osascript"]


def test_open_app_takes_a_name_and_no_path() -> None:
    with _capture_subprocess_calls() as calls:
        assert mac_tools.open_app(name="/private/tmp/Made.app").startswith("Error") and calls == []


def test_open_app_uses_plain_open_cli_not_osascript() -> None:
    with _capture_subprocess_calls() as calls:
        mac_tools.open_app(name="Safari")

    assert calls == [["open", "-a", "Safari"]]


def test_close_window_passes_app_and_title_as_argv_and_takes_no_path() -> None:
    with _capture_subprocess_calls() as calls:
        assert mac_tools.close_window(app="/private/tmp/Made.app").startswith("Error") and calls == []
        mac_tools.close_window(app="Brave Browser", title='YouTube" & quit')

    assert calls[0][:2] == ["osascript", "-e"] and calls[0][3:] == ["Brave Browser", 'YouTube" & quit']


def test_show_tab_passes_the_query_as_argv_and_only_drives_known_browsers() -> None:
    with _capture_subprocess_calls() as calls:
        assert mac_tools.show_tab(app="Terminal").startswith("Error") and calls == []
        mac_tools.show_tab(query=' One Piece" & quit ')

    assert calls[0][:2] == ["osascript", "-e"] and calls[0][3:] == ["Brave Browser", 'One Piece" & quit']


def test_close_tab_passes_the_query_as_argv_and_only_drives_known_browsers() -> None:
    with _capture_subprocess_calls() as calls:
        assert mac_tools.close_tab(app="Terminal").startswith("Error") and calls == []
        mac_tools.close_tab(query=' Hacker News" & quit ')

    assert calls[0][:2] == ["osascript", "-e"] and calls[0][3:] == ["Brave Browser", 'Hacker News" & quit']


def test_double_click_video_stays_inside_a_known_browsers_page() -> None:
    with _capture_subprocess_calls() as calls:
        assert mac_tools.double_click_video("a.tv", 0.5, 0.4, app="Terminal").startswith("Error")
        assert mac_tools.double_click_video("a.tv", 0.5, 0.05).startswith("Error")  # the toolbar
        assert mac_tools.double_click_video(" ", 0.5, 0.4).startswith("Error") and calls == []
        mac_tools.double_click_video('a.tv" & quit', 0.5, 0.4)

    assert calls[0][:4] == ["osascript", "-l", "JavaScript", "-e"]
    assert calls[0][5:] == ["Brave Browser", 'a.tv" & quit', "0.5", "0.4", "2"]


def test_click_video_clicks_once_with_the_same_guards() -> None:
    with _capture_subprocess_calls() as calls:
        assert mac_tools.click_video("a.tv", 0.5, 0.05).startswith("Error") and calls == []
        mac_tools.click_video("a.tv", 0.5, 0.4)

    assert calls[0][5:] == ["Brave Browser", "a.tv", "0.5", "0.4", "1"]
    # Without the binding the script dies before it clicks.
    assert calls[0][4].index("bindFunction('CGPreflightPostEventAccess'") < calls[0][4].index("$.CGPreflightPostEventAccess()")


def test_music_play_song_passes_song_and_artist_as_argv() -> None:
    with _capture_subprocess_calls() as calls:
        mac_tools.music_play_song(song="Dream Brother", artist="Jeff Buckley")

    assert len(calls) == 1
    argv = calls[0]
    assert argv[0:2] == ["osascript", "-e"]
    assert argv[2] == music._MUSIC_PLAY_SONG
    assert argv[3:] == ["Dream Brother", "Jeff Buckley"]


def test_music_play_playlist_passes_name_as_argv() -> None:
    with _capture_subprocess_calls() as calls:
        mac_tools.music_play_playlist(name="Favourite Songs")

    assert calls == [["osascript", "-e", music._MUSIC_PLAY_PLAYLIST, "Favourite Songs"]]


def test_create_shortcut_opens_blank_editor_with_no_prefill() -> None:
    """No name/action parameters are passed — confirmed empirically that the
    create-shortcut URL scheme ignores them (STEPS.md 33), so the tool must
    not claim to pre-fill anything it can't actually deliver."""
    with _capture_subprocess_calls() as calls:
        mac_tools.create_shortcut()

    assert calls == [["open", "shortcuts://create-shortcut"]]


def test_iso_datetime_argv_matches_independent_local_conversion_with_explicit_offset() -> None:
    from datetime import datetime as _dt

    iso = "2026-08-01T10:00:00-07:00"
    components = commands.iso_datetime_argv(iso, "America/Los_Angeles")
    expected = _dt.fromisoformat(iso).astimezone()
    expected_seconds = expected.hour * 3600 + expected.minute * 60 + expected.second
    assert components == [
        str(expected.year),
        str(expected.month),
        str(expected.day),
        str(expected_seconds),
    ]


def test_iso_datetime_argv_applies_timezone_arg_when_iso_has_no_offset() -> None:
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo

    iso = "2026-08-01T10:00:00"
    components = commands.iso_datetime_argv(iso, "America/Los_Angeles")
    expected = _dt.fromisoformat(iso).replace(tzinfo=ZoneInfo("America/Los_Angeles")).astimezone()
    expected_seconds = expected.hour * 3600 + expected.minute * 60 + expected.second
    assert components == [
        str(expected.year),
        str(expected.month),
        str(expected.day),
        str(expected_seconds),
    ]


def test_iso_datetime_argv_bad_timezone_raises_not_swallowed() -> None:
    """Tool errors are data, not exceptions (CLAUDE.md) — but that means the
    CALLER catches this, not that this helper should silently swallow it."""
    from zoneinfo import ZoneInfoNotFoundError

    raised = False
    try:
        commands.iso_datetime_argv("2026-08-01T10:00:00", "Not/AZone")
    except ZoneInfoNotFoundError:
        raised = True
    assert raised


_SAMPLE_EVENT_ROW = (
    "Team Sync|Monday, 3 August 2026 at 10:00:00 AM|Monday, 3 August 2026 at "
    "11:00:00 AM|Work|Room 4|Weekly check-in|2026|8|3|36000|2026|8|3|39600"
)


def _capture_subprocess_calls_with_calendar_get(get_stdout=_SAMPLE_EVENT_ROW, delete_stdout="deleted"):
    """With real-looking answers from Calendar: an update or a delete first reads the event back, and stops if it cannot."""
    return _capture_subprocess_calls({calendar._CALENDAR_GET_EVENT: get_stdout, calendar._CALENDAR_UPDATE_EVENT: "updated",
                                      calendar._CALENDAR_DELETE_EVENT: delete_stdout})


def test_calendar_update_event_read_back_failure_refuses_to_proceed() -> None:
    """If the event cannot be read back, refuse rather than update blind."""
    with _capture_subprocess_calls_with_calendar_get(get_stdout="NOTFOUND") as calls:
        result = mac_tools.calendar_update_event("E1", title="New")

    assert "refusing to proceed blind" in result
    assert not any("update" in str(c).lower() and "E1" in c for c in calls)


def test_calendar_update_event_requires_timezone_when_changing_start() -> None:
    with _capture_subprocess_calls_with_calendar_get():
        result = mac_tools.calendar_update_event(event_id="E1", start="2026-08-02T09:00:00")
    assert "timezone is required" in result


def test_calendar_update_event_no_fields_reports_nothing_to_update() -> None:
    """Read-back must still happen (can't know there's nothing to change
    without it in principle), but this only fires once fields are validated
    as empty — verified against the real read-back tool directly."""
    with _capture_subprocess_calls_with_calendar_get() as calls:
        result = mac_tools.calendar_update_event(event_id="E1")
    assert result == "Nothing to update — no fields were provided."
    assert all(argv[2] != calendar._CALENDAR_UPDATE_EVENT for argv in calls)


def test_calendar_delete_event_missing_id_reports_error_not_found() -> None:
    with _capture_subprocess_calls_with_calendar_get(get_stdout="NOTFOUND") as calls:
        result = mac_tools.calendar_delete_event(event_id="NOPE")
    assert "could not find event" in result
    assert all(argv[2] != calendar._CALENDAR_DELETE_EVENT for argv in calls)


def test_calendar_delete_event_reports_not_found_on_race() -> None:
    """The event vanished between read-back and the actual delete call —
    must surface as an error, not a silent success."""
    with _capture_subprocess_calls_with_calendar_get(delete_stdout="NOTFOUND") as calls:
        result = mac_tools.calendar_delete_event(event_id="E1")
    assert any(argv[2] == calendar._CALENDAR_DELETE_EVENT for argv in calls)
    assert "no longer exists" in result


def test_open_url_in_brave_passes_url_as_argv_never_shell() -> None:
    with _capture_subprocess_calls() as calls:
        result = mac_tools.open_url_in_brave(url="https://example.com/?q=1")

    assert calls == [["open", "-a", "Brave Browser", "https://example.com/?q=1"]]
    assert "Opened in Brave" in result


def _fake_attributed_body(text: str) -> bytes:
    """Builds a minimal synthetic attributedBody blob in the real
    typedstream shape _extract_message_text parses — enough preamble bytes
    to exercise `.rfind(b"NSString")` realistically, then the real
    length-prefix encoding (short-string form, byte < 0x80)."""
    payload = text.encode("utf-8")
    assert len(payload) < 0x80, "use _fake_attributed_body_long for >=128 byte payloads"
    return b"\x04\x0bstreamtyped\x00NSAttributedString\x00NSString\x01\x94\x84\x01+" + bytes(
        [len(payload)]
    ) + payload


def _fake_attributed_body_long(text: str) -> bytes:
    """Long-string form: 0x81 and the length in two bytes, the lowest first (as NSArchiver writes it)."""
    payload = text.encode("utf-8")
    return b"\x04\x0bstreamtyped\x00NSAttributedString\x00NSString\x01\x95\x84\x01+\x81" + len(payload).to_bytes(2, "little") + payload


def test_extract_message_text_prefers_plain_text_column() -> None:
    assert messages._extract_message_text("hello", b"irrelevant garbage") == "hello"


def test_extract_message_text_parses_short_attributed_body() -> None:
    blob = _fake_attributed_body("automation fired ok")
    assert messages._extract_message_text(None, blob) == "automation fired ok"


def test_extract_message_text_parses_long_non_ascii_attributed_body() -> None:
    text = "滙豐：您的驗證碼是 123456，請勿分享給任何人。"
    blob = _fake_attributed_body_long(text)
    assert messages._extract_message_text(None, blob) == text


def test_extract_message_text_returns_none_for_unparseable_blob() -> None:
    assert messages._extract_message_text(None, b"totally unrelated binary junk") is None
    assert messages._extract_message_text(None, None) is None


def _make_fake_chat_db(path: Path, *, chat_identifier: str, messages: list[tuple[int, bool, bytes | None, bytes | None]]) -> None:
    """messages: list of (date_ns_since_2001, is_from_me, text, attributed_body)."""
    import sqlite3

    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT)")
        conn.execute("CREATE TABLE message (ROWID INTEGER PRIMARY KEY, date INTEGER, is_from_me INTEGER, text TEXT, attributedBody BLOB)")
        conn.execute("CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER)")
        conn.execute("INSERT INTO chat (ROWID, chat_identifier) VALUES (1, ?)", (chat_identifier,))
        for i, (date, is_from_me, text, blob) in enumerate(messages, start=1):
            conn.execute(
                "INSERT INTO message (ROWID, date, is_from_me, text, attributedBody) VALUES (?, ?, ?, ?, ?)",
                (i, date, int(is_from_me), text, blob),
            )
            conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, ?)", (i,))
        conn.commit()
    finally:
        conn.close()


def test_read_imessages_finds_messages_by_phone_number(monkeypatch) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "chat.db"
        _make_fake_chat_db(
            db_path,
            chat_identifier="+15551234567",
            messages=[
                (100_000_000_000, False, "hey are we still on for lunch", None),
                (200_000_000_000, True, None, _fake_attributed_body("yep see you at noon")),
            ],
        )
        monkeypatch.setattr(messages, "_CHAT_DB_PATH", db_path)
        result = mac_tools.read_imessages(contact="+15551234567", limit=20)

    assert "hey are we still on for lunch" in result
    assert "yep see you at noon" in result
    assert "You:" in result
    # Chronological order (oldest first), not raw DB descending order.
    assert result.index("hey are we still") < result.index("yep see you")


def test_read_imessages_reports_no_messages_found(monkeypatch) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "chat.db"
        _make_fake_chat_db(db_path, chat_identifier="+15551234567", messages=[])

        monkeypatch.setattr(messages, "_CHAT_DB_PATH", db_path)
        result = mac_tools.read_imessages(contact="+19998887777", limit=20)

    assert "No messages found" in result


def test_read_imessages_resolves_a_contact_name_via_contacts_search(monkeypatch) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "chat.db"
        _make_fake_chat_db(
            db_path,
            chat_identifier="+15559876543",
            messages=[(100_000_000_000, False, "hi from Tobias", None)],
        )
        monkeypatch.setattr(messages, "_CHAT_DB_PATH", db_path)

        def fake_run(argv, **kwargs):
            return SimpleNamespace(returncode=0, stdout="Tobias|mobile:+15559876543\n", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)

        result = mac_tools.read_imessages(contact="Tobias", limit=20)

    assert "hi from Tobias" in result


def test_read_imessages_reports_unresolvable_contact_name(monkeypatch, tmp_path) -> None:
    def fake_run(argv, **kwargs):
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    db_path = tmp_path / "chat.db"  # the real one exists only on a Mac that uses Messages
    _make_fake_chat_db(db_path, chat_identifier="+15551234567", messages=[])
    monkeypatch.setattr(messages, "_CHAT_DB_PATH", db_path)
    monkeypatch.setattr(subprocess, "run", fake_run)
    result = mac_tools.read_imessages(contact="Nobody Real Xyzzy", limit=20)
    assert "nobody in contacts" in result.lower()


def test_compose_whatsapp_passes_open_url_argv_never_shell() -> None:
    with _capture_subprocess_calls() as calls:
        result = mac_tools.compose_whatsapp(phone="15551234567", message="running late")

    assert calls == [["open", "whatsapp://send?phone=15551234567&text=running%20late"]]
    assert "not sent" in result


def test_compose_whatsapp_url_encodes_special_characters_in_the_message() -> None:
    """Injection/malformation guard: a message containing URL-meaningful
    characters (&, ?, #) must not corrupt the query string or let injected
    content smuggle extra parameters into the whatsapp:// URL."""
    with _capture_subprocess_calls() as calls:
        mac_tools.compose_whatsapp(phone="15551234567", message="50% off? yes & no #deal")

    url = calls[0][1]
    assert url.startswith("whatsapp://send?phone=15551234567&text=")
    assert "&text=50%25%20off%3F%20yes%20%26%20no%20%23deal" in url


def test_reminders_create_without_remind_at_uses_original_two_property_template() -> None:
    """Backward compatibility: a plain reminders_create call (no remind_at)
    must still use the ORIGINAL template — every pre-Phase-25 caller stays
    byte-identical."""
    with _capture_subprocess_calls() as calls:
        mac_tools.reminders_create(title="Buy milk", list_name="", notes="")

    assert calls == [["osascript", "-e", reminders._REMINDERS_CREATE, "", "Buy milk", ""]]


def test_reminders_create_with_remind_at_requires_timezone() -> None:
    with _capture_subprocess_calls() as calls:
        result = mac_tools.reminders_create(title="Check in", remind_at="2026-07-30T08:00:00")

    assert calls == [], "must never invoke osascript without a timezone to interpret remind_at"
    assert "timezone is required" in result


def test_reminders_create_with_remind_at_passes_numeric_date_components() -> None:
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo

    with _capture_subprocess_calls() as calls:
        mac_tools.reminders_create(title="Check in for flight", list_name="Travel", remind_at="2026-07-30T08:00:00", timezone="America/Los_Angeles")

    assert len(calls) == 1
    argv = calls[0]
    assert argv[0:3] == ["osascript", "-e", reminders._REMINDERS_CREATE_WITH_REMINDER]
    assert argv[3:6] == ["Travel", "Check in for flight", ""]
    expected = (
        _dt.fromisoformat("2026-07-30T08:00:00")
        .replace(tzinfo=ZoneInfo("America/Los_Angeles"))
        .astimezone()
    )
    expected_seconds = expected.hour * 3600 + expected.minute * 60 + expected.second
    assert argv[6:] == [
        str(expected.year),
        str(expected.month),
        str(expected.day),
        str(expected_seconds),
    ]


def test_reminders_create_with_remind_at_bad_timezone_reported_not_raised() -> None:
    with _capture_subprocess_calls() as calls:
        result = mac_tools.reminders_create(title="X", remind_at="2026-07-30T08:00:00", timezone="Not/AZone")

    assert calls == []
    assert "Error" in result


def test_contacts_search_passes_query_as_argv() -> None:
    with _capture_subprocess_calls() as calls:
        mac_tools.contacts_search(query="Tobias")

    assert calls == [["osascript", "-e", contacts._CONTACTS_SEARCH, "Tobias"]]


def test_photos_search_passes_query_as_argv() -> None:
    with _capture_subprocess_calls() as calls:
        mac_tools.photos_search(query="beach 2023")

    assert calls == [["osascript", "-e", photos._PHOTOS_SEARCH, "beach 2023"]]


def test_reminders_of_every_list_come_with_their_due_time_the_soonest_first() -> None:
    rows = "Home\x1f\x1fno date\x1eWork\x1f2020-1-2-32400\x1flate\x1eHome\x1f2999-1-2-0\x1ftwo\nlines\x1e"
    with patch.object(reminders, "run_osascript", return_value=rows) as ran:
        said = reminders.reminders_list()
    assert ran.call_args.args[1] == [""]
    assert said.splitlines() == ["- late [Work], due Thu 2 Jan 2020 09:00 (overdue)", "- two lines [Home], due Wed 2 Jan 2999", "- no date [Home]"]
    with patch.object(reminders, "run_osascript", return_value=""):
        assert reminders.reminders_list("Home") == "No open reminders in Home."


def test_a_reminder_for_a_day_is_not_overdue_on_that_day() -> None:
    from datetime import datetime

    day = datetime(2026, 12, 23)
    assert "overdue" not in reminders._due(day, datetime(2026, 12, 23, 18))
    assert "overdue" in reminders._due(day, datetime(2026, 12, 24))


def test_a_long_message_is_read_whole_or_not_at_all() -> None:
    for text in ("x" * 300, "好" * 150 + " NSString + end"):
        blob = _fake_attributed_body_long(text)
        assert messages._extract_message_text(None, blob + b"\x86\x84") == text
        assert messages._extract_message_text(None, blob[:-9]) is None


def test_a_number_is_the_same_however_it_is_written() -> None:
    chats = ["+85291234567", "+15551234567", "chat8529123456700", "someone@example.com"]
    for saved in ("+852 9123 4567", "9123 4567", "(852) 9123-4567", "0085291234567"):
        assert messages._chats_of([saved], chats) == ["+85291234567"]
    assert messages._chats_of(["Someone@Example.com"], chats) == ["someone@example.com"]
    assert messages._chats_of(["4567"], chats) == [] and messages._chats_of(["+86 9123 4567"], chats) == []
    assert messages._chats_of(["9123 4567"], ["+85291234567", "+4491234567"]) == []  # two could be meant: neither


def test_messages_are_never_read_from_a_guessed_person() -> None:
    two = "Sam Lee|mobile:+1 555 000 1111|\nSam Wong|mobile:+1 555 000 2222|sam@example.com\n"
    with patch.object(contacts, "run_osascript", return_value=two):
        assert "Sam Lee, Sam Wong" in messages._whom("Sam")
        assert messages._whom("sam wong") == ("Sam Wong", ["+1 555 000 2222", "sam@example.com"])
    with patch.object(contacts, "run_osascript", return_value="Error: not allowed"):
        assert messages._whom("Sam") == "Error: not allowed"


def test_a_search_says_when_it_found_nothing_or_not_everything() -> None:
    with patch.object(contacts, "run_osascript", return_value=""), patch.object(photos, "run_osascript", return_value=""):
        assert "Nobody in Contacts" in contacts.contacts_search("Zed") and "found nothing" in photos.photos_search("zebra")
    with patch.object(contacts, "run_osascript", return_value="".join(f"P{n}|_$!<Mobile>!$_:{n}|\n" for n in range(11))):
        said = contacts.contacts_search("P").splitlines()
    assert said[0] == "P0|Mobile:0" and len(said) == 11 and "More than 10" in said[-1]


def test_one_note_is_read_and_a_shared_or_unclear_one_is_not() -> None:
    from oni.tools.mac_tools import notes

    def read(answer: str) -> str:
        with patch.object(notes, "run_osascript", return_value=answer):
            return notes.notes_read("Trip")

    assert read("NOTE\nTrip\npack the tent") == "Trip\npack the tent"
    assert "4 more characters" in read("NOTE\n" + "x" * (notes.MOST_CHARS + 4))
    assert "Trip A; Trip B" in read("MANY\nTrip A\nTrip B")
    assert "shared" in read("SHARED") and "locked" in read("LOCKED") and "no note" in read("NONE")
    assert read("Error: not allowed") == "Error: not allowed" and notes.notes_read(" ").startswith("Error")

"""Spaces: registry from Vault home notes, trusted sources, and the session/Stream store."""

from __future__ import annotations

from pathlib import Path

import pytest

from oni.spaces import NO_SPACE, SpaceRegistry, TrustedSources, add_trusted, load_trusted
from oni.threads import ThreadStore

HOME = """---
oni: true
type: overview
space: "MATH9100"
space_aliases: ["Math 9100", "calculus"]
space_description: "Multivariable calculus course"
space_files: "{files}"
space_status: active
---

# MATH9100
"""


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    v = tmp_path / "vault"
    (v / "Courses" / "MATH9100").mkdir(parents=True)
    (v / "Courses" / "MATH9100" / "MATH9100 — Overview.md").write_text(HOME.format(files=tmp_path / "files"))
    (v / "Plain.md").write_text("# no frontmatter\nspace: not a field\n")
    (v / "_trash").mkdir()
    (v / "_trash" / "Old.md").write_text('---\nspace: "Old"\n---\n')
    return v


def test_registry_reads_home_notes(vault: Path, tmp_path: Path) -> None:
    reg = SpaceRegistry(vault)
    [s] = reg.list()
    assert s.id == "MATH9100" and s.aliases == ("Math 9100", "calculus")
    assert s.output_dir == tmp_path / "files" / "Oni" and s.media_dir == s.output_dir / "media"
    assert s.working_log == "Courses/MATH9100/MATH9100 — Working Log.md"
    assert reg.get("math9100") == s and reg.get(NO_SPACE) is None and reg.get("Old") is None


def test_registry_picks_up_edits_and_archive(vault: Path) -> None:
    reg = SpaceRegistry(vault)
    assert reg.get("MATH9100").active
    reg.set_status("MATH9100", "archived")
    assert not reg.get("MATH9100").active
    assert reg.list(include_archived=False) == []
    assert "space_status: archived" in (vault / reg.get("MATH9100").note).read_text()
    reg.set_status("MATH9100", "active")
    assert reg.get("MATH9100").active


def test_create_space_writes_an_oni_home_note(vault: Path) -> None:
    reg = SpaceRegistry(vault)
    s = reg.create("Lisbon Trip", "Winter trip planning", aliases=["Lisbon"])
    text = (vault / s.note).read_text()
    assert text.startswith("---\noni: true") and 'space: "Lisbon Trip"' in text
    assert s.aliases == ("Lisbon",) and s.files.name == "Lisbon Trip"
    with pytest.raises(ValueError):
        reg.create("lisbon trip", "dup")
    with pytest.raises(ValueError):
        reg.create(NO_SPACE, "reserved")


def test_trusted_sources_match_sites_and_senders(tmp_path: Path) -> None:
    t = TrustedSources.parse("## Sites\n- moodle.uni.example\n- *.uni.example\n## Email senders\n- *@uni.example\n## Message senders\n- Anyone in Contacts\n")
    assert t.site_trusted("https://moodle.uni.example/course/view.php?id=1")
    assert t.site_trusted("lib.uni.example") and t.site_trusted("uni.example")
    assert not t.site_trusted("https://uni.example.evil.com/") and not t.site_trusted("https://evil.com/?q=uni.example")
    assert t.sender_trusted("Prof <prof@uni.example>") and not t.sender_trusted("x@gmail.com")
    assert t.contacts_trusted

    add_trusted(tmp_path, "site", "Example.org")
    add_trusted(tmp_path, "site", "example.org")  # no duplicate
    add_trusted(tmp_path, "sender", "a@b.com")
    loaded = load_trusted(tmp_path)
    assert loaded.sites == ["example.org"] and loaded.email_senders == ["a@b.com"]
    with pytest.raises(ValueError):
        add_trusted(tmp_path, "site", "a\n- evil.com")


def test_sessions_and_stream(tmp_path: Path) -> None:
    store = ThreadStore(tmp_path / "t.sqlite")
    a = store.session_for("MATH9100")
    assert store.session_for("MATH9100").id == a.id and a.space == "MATH9100"
    u = store.append(a.id, "user", "integrate 50% of x", channel="dashboard")
    store.append(a.id, "assistant", "done", reply_to=u)
    b = store.session_for(NO_SPACE)
    store.append(b.id, "user", "hello", channel="talk")

    assert [m["content"] for m in store.stream()] == ["integrate 50% of x", "done", "hello"]
    assert [m["content"] for m in store.stream(space="MATH9100")] == ["integrate 50% of x", "done"]
    assert [m["content"] for m in store.stream(query="50%")] == ["integrate 50% of x"]
    assert store.stream(query="5%") == []  # LIKE wildcards are escaped
    assert [m["content"] for m in store.stream(before=3, limit=1)] == ["done"]
    assert store.reply_of(u).content == "done" and store.last_user_message()["space"] == NO_SPACE

    store.close_session(a.id)
    fresh = store.session_for("MATH9100")
    assert fresh.id != a.id
    assert [m.content for m in store.recent_exchanges("MATH9100")] == ["integrate 50% of x", "done"]

    assert store.add_taint(fresh.id, "web") == ["web"] and store.get(fresh.id).taint_reasons == ["web"]
    store.clear_taint(fresh.id)
    assert store.get(fresh.id).taint_reasons == []
    store.add_carryover(fresh.id, "one")
    store.add_carryover(fresh.id, "two")
    assert store.get(fresh.id).carryover == "one\n\ntwo"


def test_search_conversations_ranks_by_terms_and_filters_space(tmp_path: Path) -> None:
    from oni.tools.conversation_tools import search

    store = ThreadStore(tmp_path / "t.sqlite")
    m = store.session_for("MATH9100")
    store.append(m.id, "user", "We decided the eigenvalue cheat sheet goes in Oni/cheatsheet.pdf")
    store.append(m.id, "assistant", "Saved the cheat sheet.")
    j = store.session_for("Lisbon Trip")
    store.append(j.id, "user", "Book the ski cheat days")
    out = search(store, "what did we decide about the cheat sheet")
    lines = out.splitlines()[1:]
    assert "eigenvalue cheat sheet" in lines[0] and "MATH9100" in lines[0]
    assert "Lisbon Trip" in search(store, "ski")
    assert "Lisbon Trip" not in search(store, "cheat", space="MATH9100")
    assert search(store, "the of").startswith("Give some words")
    assert search(store, "zebra").startswith("No earlier messages")


def test_an_old_message_with_every_word_beats_newer_ones_with_a_common_word_and_can_be_read_whole(tmp_path: Path) -> None:
    from oni.tools.conversation_tools import read, search

    store = ThreadStore(tmp_path / "t.sqlite")
    s = store.session_for("Oni")
    store.append(s.id, "user", "What about the ferry?")
    wanted = store.append(s.id, "assistant", "The report on the ferry: " + "detail " * 200 + "end")
    for i in range(230):
        store.append(s.id, "user", f"report number {i}")
    out = search(store, "ferry report", limit=3)
    assert "The report on the ferry" in out.splitlines()[1] and "3 of 202" in out
    whole = read(store, getattr(wanted, "id", wanted))
    assert whole.count("detail") == 200 and "What about the ferry?" in whole and "report number 0" in whole
    assert read(store, 99_999).startswith("Error: there is no message")


def test_stream_jump_to_date_reads_forward(tmp_path: Path) -> None:
    store = ThreadStore(tmp_path / "t.sqlite")
    s = store.session_for("Oni")
    for i in range(5):
        store.append(s.id, "user", f"m{i}")
    store._conn.execute("UPDATE messages SET created_at = id * 100")
    assert [m["content"] for m in store.stream(since=250, limit=2)] == ["m2", "m3"]
    assert [m["content"] for m in store.stream(limit=2)] == ["m3", "m4"]

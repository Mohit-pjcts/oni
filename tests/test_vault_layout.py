from pathlib import Path

import yaml

from oni import calendar_store, diary_store
from oni.config import get_settings
from oni.spaces import SpaceRegistry
from oni.vault import Vault
from oni.vault.layout import HOMES


def test_new_layout_only_when_present():
    root = get_settings().vault_dir
    vault = Vault(root)
    assert calendar_store.added_note_path().parent == root
    (root / "System").mkdir(parents=True)
    (root / "System/Guide.md").touch()
    (root / "Subjects").mkdir()
    assert calendar_store.added_note_path().parent == root / "Subjects/Calendar"
    vault.create("Waves", "The tide")
    path = root / "Subjects/Waves.md"
    assert "type: subject" in path.read_text()
    path.write_text(path.read_text().replace("type: subject", "type: project\naliases: [Swell]"))
    vault.update("Waves", "New tide")
    assert "aliases: [Swell]" in path.read_text() and "type: project" in path.read_text()
    vault.writeback("Bring boots", "test")
    for filename in ("Inbox.md", "Write-back Log.md"):
        assert "updated:" in (root / "System" / filename).read_text()
    space = SpaceRegistry(root).create("Beach", "Sailing")
    assert Path(space.note).parent == Path("Subjects/Spaces")
    diary_store.write_diary_entry("First trip")
    assert diary_store.list_diary_entries()[0].content == "First trip"
    assert len(list((root / "Journal/Diary").glob("*.md"))) == 1
    assert not list(root.glob("*.md"))


def test_new_notes_are_filed_by_what_they_are_about():
    root = get_settings().vault_dir
    vault = Vault(root)
    vault.create("Guest", "Plays chess", "person")
    assert (root / "Guest.md").exists()  # the older layout has no homes
    (root / "System").mkdir()
    (root / "System/Guide.md").touch()
    (root / "Subjects").mkdir()
    for title, about, home in (("Ann", "person", "People"), ("Kite", "project", "Projects"), ("Algebra", "course", "Courses"),
                               ("Dentist", "life", "Life"), ("Tides", "subject", "Subjects"), ("Odd", "../x", "Subjects")):
        vault.create(title, "Body", about)
        assert f"type: {about if about in HOMES else 'subject'}" in (root / home / f"{title}.md").read_text()
    assert vault.create("Ann", "Again", "project").startswith("Error")


def test_log_and_inbox_lines_never_land_in_the_front_matter():
    root = get_settings().vault_dir
    root.mkdir(parents=True, exist_ok=True)
    head = "---\noni: true\ntags:\n- changelog\n- agents\n---\n"
    for name in ("Write-back Log", "Inbox"):
        (root / f"{name}.md").write_text(head + "# Title\n\n- older\n")
    vault = Vault(root)
    vault.writeback("Bring boots", "test")
    vault.log_change("moved a note")
    for name in ("Write-back Log", "Inbox"):
        text = (root / f"{name}.md").read_text()
        front, body = text[4:].split("\n---\n", 1)
        assert yaml.safe_load(front)["tags"] == ["changelog", "agents"]
        assert body.index("- **20" if name.startswith("W") else "Bring boots") < body.index("- older")

from pathlib import Path

from oni import calendar_store, diary_store
from oni.config import get_settings
from oni.spaces import SpaceRegistry
from oni.vault import Vault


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

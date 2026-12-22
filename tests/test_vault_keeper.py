import os
import time
from datetime import date

import pytest

from oni.vault import Vault, keeper
from oni.vault.index import chunk_note


@pytest.fixture
def root(tmp_path):
    for folder in ("System", "Subjects", "Archive/Courses/Semester 1 (2025-26)"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "System/Guide.md").write_text("---\ntype: guide\n---\n# Guide\n")
    return tmp_path


def note(root, rel, text="Body", kind="person", age=600.0, extra=""):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ntype: {kind}\nsummary: A note.\n{extra}---\n{text}\n")
    os.utime(path, (time.time() - age,) * 2)
    return path


def test_misplaced_notes_go_home_with_their_text_untouched(root):
    places = {
        "Ann.md": "People/Ann.md", "Career/Offer.md": "Life/Career/Offer.md", "Diary/Monday.md": "Journal/Diary/Monday.md",
        "Semester 1 (2025-26)/Logic.md": "Archive/Courses/Semester 1 (2025-26)/Logic.md",
        "Semester 4 (2027-28)/Graphs.md": "Courses/Semester 4 (2027-28)/Graphs.md",
    }
    before = {rel: note(root, rel, rel).read_bytes() for rel in places}
    note(root, "README.md", kind="guide")
    note(root, "People/Bea.md")
    assert dict(keeper.tidy(root)) == places
    assert all((root / new).read_bytes() == before[old] for old, new in places.items())
    assert (root / "README.md").exists() and keeper.tidy(root) == []


def test_never_moves_what_is_risky(root):
    note(root, "People/Ann.md", "old")
    note(root, "Ann.md", "other")  # the same title twice: a person decides
    note(root, "Fresh.md", age=1)
    note(root, "Strange folder/X.md")
    (root / "Link.md").symlink_to(root / "People/Ann.md")
    assert keeper.tidy(root) == []
    found = keeper.check(root)
    assert found["Two notes with one title"] == ["Ann.md and People/Ann.md"]
    assert "Strange folder/X.md" in found["In the wrong folder"]
    note(root, "Cy.md")
    (root / ".git").mkdir()
    (root / ".git/MERGE_HEAD").touch()
    assert keeper.tidy(root) == []


def test_an_older_layout_is_left_alone(tmp_path):
    note(tmp_path, "Ann.md")
    assert keeper.keep(tmp_path, lambda _: pytest.fail("nothing to log")) == []
    assert [p.name for p in tmp_path.iterdir()] == ["Ann.md"]


def test_health_note_changes_only_with_the_findings(root):
    note(root, "People/Ann.md", "See [[Nobody]] and [[Bea|her]] and [[People/Bea]]", extra="aliases: [Annie, Bee]\n")
    note(root, "People/Bea.md", extra="aliases: [Bee]\n")
    logged = []
    note(root, "Cy.md")
    keeper.keep(root, logged.append)
    assert "Cy.md → People/Cy.md" in logged[0]
    health = root / keeper.HEALTH
    text = health.read_text()
    assert "Ann.md → Nobody" in text and "→ Bea" not in text and "bee: People/Ann.md and People/Bea.md" in text
    os.utime(health, (1, 1))
    keeper.keep(root, logged.append)
    assert health.stat().st_mtime == 1 and len(logged) == 1


def test_names_and_summary_are_searched(root):
    vault = Vault(root)
    vault.create("Annabel Lee", "Lives by the sea", "person", "Mohit's: friend \"A\"", ["Annie", "Bel"])
    path = root / "People/Annabel Lee.md"
    first = chunk_note("Annabel Lee", "x", path.read_text())[0]
    assert first.text == "Annabel Lee\nAlso called Annie, Bel. Mohit's: friend \"A\"" and first.end == 0
    assert vault.search("Annie")[0].path == "People/Annabel Lee.md"
    vault.update("Annie", "Moved inland", "Moved away")
    assert path.read_text().count("summary:") == 1 and 'summary: "Moved away"' in path.read_text() and "Bel" in path.read_text()


def test_a_note_is_found_by_an_old_path_or_another_name(root):
    vault = Vault(root)
    path = note(root, "Life/Career/Offer.md", extra="oni: true\naliases: [The Job]\n")
    assert vault.resolve("Career/Offer.md") == vault.resolve("the job") == path
    assert "another name" in vault.create("The Job", "x")
    assert vault.delete("The Job").startswith("Error") and path.exists()
    note(root, "Life/Other.md", extra="aliases: [The Job]\n")
    assert vault.resolve("The Job") is None  # two notes claim it
    note(root, "Oni — Trusted Sources.md", extra="aliases: [Sites]\n")
    assert vault.resolve("Sites") is None and vault.resolve("Old/Oni — Trusted Sources.md") is None


def test_no_false_alarms_for_code_and_redirects(root):
    note(root, "Courses/R.md", 'Use `x[["a"]]` or\n```r\ny[["b"]]\n```\n', kind="lecture")
    note(root, "People/Ann.md", extra="aliases: [Annie]\n")
    (note(root, "People/Annie.md", "See [[Ann]]", kind="redirect"))
    assert keeper.check(root) == {}


def test_an_old_now_note_is_flagged(root):
    note(root, "System/Now.md", kind="status", extra="updated: '2026-12-01'\n")
    assert keeper.check(root, date(2026, 12, 8)) == {}
    assert keeper.check(root, date(2026, 12, 9))["Out of date"] == ["System/Now.md, last updated 2026-12-01"]


def test_two_dates_after_a_merge_become_the_newest(root):
    path = root / "System/Inbox.md"
    path.write_text("---\ntype: inbox\nupdated: '2026-12-25'\nupdated: 2026-12-24\ntags:\n- a\n---\nupdated: in the text\nupdated: twice\n")
    keeper.keep(root, lambda _: None)
    assert path.read_text() == "---\ntype: inbox\ntags:\n- a\nupdated: '2026-12-25'\n---\nupdated: in the text\nupdated: twice\n"

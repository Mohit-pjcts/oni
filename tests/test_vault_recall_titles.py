from evals.vault_recall import _matches


def test_moved_note_keeps_periods_in_its_title():
    assert _matches("Old/Release 1.2.md", "Subjects/Release 1.2.md")
    assert _matches("Release 1.2", "Subjects/Release 1.2.md")
    assert not _matches("Release 1.2", "Subjects/Release 1.md")

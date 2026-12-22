"""Items made during a Space turn carry the Space as a tag (plan decision 17); the board and calendar stay global."""

from pathlib import Path

from oni.board import Board
from oni.media import SPACE_MEDIA, current_space


def test_board_tasks_record_the_space_and_old_boards_migrate(tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / "board.sqlite"
    con = sqlite3.connect(db)  # a board made before Spaces, without the column
    con.executescript("CREATE TABLE board_items (id TEXT PRIMARY KEY, col TEXT NOT NULL, ref TEXT NOT NULL UNIQUE, "
                      "priority TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', "
                      "position INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);")
    con.close()
    board = Board(db)
    plain = board.create("global task")
    tagged = board.create("revise ch 3", space="MATH9100")
    assert plain.space is None and tagged.space == "MATH9100" and "#MATH9100" in tagged.line()
    assert [t.space for t in board.list()] == [None, "MATH9100"]


def test_current_space_follows_the_turn_context(tmp_path: Path) -> None:
    assert current_space() is None
    token = SPACE_MEDIA.set(("Lisbon Trip", tmp_path))
    try:
        assert current_space() == "Lisbon Trip"
    finally:
        SPACE_MEDIA.reset(token)

import httpx
import pytest

from oni.board import Board, BoardError
from oni.server import create_app
from oni.tools.server import build_server

from .test_server import FakeEngine
from .test_tools import call, make_ctx


def test_refs_are_sequential_and_never_reused(tmp_path):
    b = Board(tmp_path / "b.sqlite")
    assert [b.create("a").ref, b.create("b").ref] == ["ONI-1", "ONI-2"]
    b.delete("ONI-2")
    assert b.create("c").ref == "ONI-3"


def test_move_update_delete_by_ref_or_id_and_ordering(tmp_path):
    b = Board(tmp_path / "b.sqlite")
    t1, t2 = b.create("one", priority="high"), b.create("two")
    assert b.move("ONI-1", "done").column == "done"
    assert b.move(t2.id, "done").position == 1  # appended after the first card in that column
    assert b.update("ONI-1", title=" renamed ", priority="low").title == "renamed"
    assert [t.ref for t in b.list()] == ["ONI-1", "ONI-2"]
    assert b.delete("ONI-1").ref == "ONI-1" and t1.ref
    with pytest.raises(BoardError, match="no task"):
        b.move("ONI-1", "todo")


def test_validation(tmp_path):
    b = Board(tmp_path / "b.sqlite")
    for bad in (lambda: b.create(" "), lambda: b.create("x", column="later"), lambda: b.create("x", priority="urgent")):
        with pytest.raises(BoardError):
            bad()
    t = b.create("x")
    with pytest.raises(BoardError):
        b.update(t.ref, title="  ")


async def test_board_tools_through_mcp_are_ungated_data_errors(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    server = build_server(ctx)
    assert "Added ONI-1 [todo]" in await call(server, "add_board_task", title="Buy chain", priority="high")
    assert "Moved ONI-1 [in-progress]" in await call(server, "move_board_task", ref="ONI-1", column="in-progress")
    assert "ONI-1 [in-progress] (high)" in await call(server, "list_board_tasks")
    assert (await call(server, "move_board_task", ref="ONI-9", column="done")).startswith("Error: no task")
    assert "Deleted ONI-1" in await call(server, "delete_board_task", ref="ONI-1")
    assert await call(server, "list_board_tasks") == "The board is empty."
    from oni.policy import TurnState, decide
    dirty = TurnState("t")
    dirty.mark("x")
    assert decide("mcp__oni__delete_board_task", {}, dirty).kind == "allow"


async def test_board_rest_api_roundtrip():
    app = create_app(engine=FakeEngine())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        t = (await c.post("/board", json={"title": "Ship it"})).json()
        assert t["ref"] == "ONI-1" and t["column"] == "todo"
        moved = (await c.patch("/board/ONI-1", json={"column": "done", "priority": "high"})).json()
        assert moved["column"] == "done" and moved["priority"] == "high"
        assert (await c.post("/board", json={"title": "x", "column": "nope"})).status_code == 422
        assert (await c.patch("/board/ONI-9", json={"title": "x"})).status_code == 404
        assert [x["ref"] for x in (await c.get("/board")).json()] == ["ONI-1"]
        assert (await c.delete("/board/ONI-1")).status_code == 200

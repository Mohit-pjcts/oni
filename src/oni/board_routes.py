"""HTTP API for the board."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from oni.board import Board, BoardError


class NewTask(BaseModel):
    title: str
    column: str = "todo"
    priority: str = "medium"
    description: str = ""


class TaskPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    priority: str | None = None
    column: str | None = None
    position: int | None = None  # index within the column, for drag-and-drop


def build_board_router(board: Board) -> APIRouter:
    api = APIRouter()

    def board_call(fn, *a):
        try:
            return fn(*a).to_dict()
        except BoardError as e:
            raise HTTPException(404 if str(e).startswith("no task") else 422, str(e)) from None

    @api.get("/board")
    async def board_list():
        return [t.to_dict() for t in board.list()]

    @api.post("/board", status_code=201)
    async def board_add(body: NewTask):
        return board_call(board.create, body.title, body.column, body.priority, body.description)

    @api.patch("/board/{ref}")
    async def board_patch(ref: str, body: TaskPatch):
        if body.column is not None:
            board_call(board.move, ref, body.column, body.position)
        return board_call(board.update, ref, body.title, body.description, body.priority)

    @api.delete("/board/{ref}")
    async def board_delete(ref: str):
        return board_call(board.delete, ref)

    return api

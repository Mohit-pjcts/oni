"""Kanban board tools: full CRUD, deliberately ungated (local, reversible; Mohit's v1 call)."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from oni.board import Board, BoardError
from oni.media import current_space
from oni.tools.context import ToolContext

EMPTY = "The board is empty. That is only the board: what is open for Mohit is in the Vault note System/Now.md, if there is one."


def register(server: MCPServer, ctx: ToolContext) -> None:
    board: Board = ctx.extras.get("board") or Board()
    ctx.extras["board"] = board

    @server.tool()
    def list_board_tasks() -> str:
        """List every task on the kanban board (columns: todo, in-progress, in-review, done) by ref like ONI-3."""
        tasks = board.list()
        return "\n".join(t.line() for t in tasks) if tasks else EMPTY

    @server.tool()
    def add_board_task(title: str, column: str = "todo", priority: str = "medium", description: str = "") -> str:
        """Add a task to the board. column: todo|in-progress|in-review|done. priority: high|medium|low."""
        try:
            return "Added " + board.create(title, column, priority, description, space=current_space()).line()
        except BoardError as e:
            return f"Error: {e}"

    @server.tool()
    def update_board_task(ref: str, title: str | None = None, description: str | None = None, priority: str | None = None) -> str:
        """Edit a task's title, description or priority. `ref` is like ONI-3."""
        try:
            return "Updated " + board.update(ref, title, description, priority).line()
        except BoardError as e:
            return f"Error: {e}"

    @server.tool()
    def move_board_task(ref: str, column: str) -> str:
        """Move a task to another column: todo, in-progress, in-review or done. `ref` is like ONI-3."""
        try:
            return "Moved " + board.move(ref, column).line()
        except BoardError as e:
            return f"Error: {e}"

    @server.tool()
    def delete_board_task(ref: str) -> str:
        """Delete a task from the board. `ref` is like ONI-3."""
        try:
            return "Deleted " + board.delete(ref).line()
        except BoardError as e:
            return f"Error: {e}"

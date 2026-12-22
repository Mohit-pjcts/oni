"""``search_conversations``: Oni's way back into older parts of the Stream.

A Space session is kept small (it rolls over at ~20k tokens), so anything said before the current
session is found here instead of being carried in context. Plain keyword search over Oni's own
transcript (``threads.sqlite``), newest first; it reads only Mohit's and Oni's messages.
"""

from __future__ import annotations

import re
from datetime import datetime

from mcp.server.mcpserver import MCPServer

from oni.threads import ThreadStore
from oni.tools.context import ToolContext

MAX_RESULTS = 12
SNIPPET = 360
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "it", "my", "me", "i", "we", "what", "when",
        "did", "do", "about", "that", "this", "with", "was", "were", "be"}


def _terms(query: str) -> list[str]:
    words = re.findall(r"[\w@.+-]{2,}", query.lower())
    return [w for w in words if w not in STOP][:8]


def _snippet(text: str, terms: list[str]) -> str:
    low = text.lower()
    at = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, at - SNIPPET // 3)
    piece = text[start:start + SNIPPET].replace("\n", " ")
    return ("…" if start else "") + piece + ("…" if start + SNIPPET < len(text) else "")


def search(store: ThreadStore, query: str, space: str = "", limit: int = MAX_RESULTS) -> str:
    terms = _terms(query)
    if not terms:
        return "Give some words to search for."
    hits: dict[int, tuple[int, dict]] = {}
    for term in terms:
        for row in store.stream(limit=200, space=space or None, query=term):
            score, _ = hits.get(row["id"], (0, row))
            hits[row["id"]] = (score + 1, row)
    if not hits:
        where = f" in {space}" if space else ""
        return f"No earlier messages{where} mention {query!r}."
    ranked = sorted(hits.values(), key=lambda h: (h[0], h[1]["id"]), reverse=True)[: max(1, min(limit, 30))]
    lines = []
    for score, row in ranked:
        when = datetime.fromtimestamp(row["created_at"]).strftime("%Y-%m-%d %H:%M")
        who = "Mohit" if row["role"] == "user" else "Oni"
        lines.append(f"- [{when} · {row['space']} · {who} · msg {row['id']}] {_snippet(row['content'], terms)}")
    return f"{len(lines)} earlier messages (best matches first):\n" + "\n".join(lines)


def register(server: MCPServer, ctx: ToolContext) -> None:
    opened: list[ThreadStore] = []  # opened on first use, so listing the tools never touches the database

    def store() -> ThreadStore:
        if not opened:
            opened.append(ThreadStore(ctx.settings.db_path("threads.sqlite")))
        return opened[0]

    @server.tool()
    def search_conversations(query: str, space: str = "", limit: int = MAX_RESULTS) -> str:
        """Search everything Mohit and you said earlier, across all Spaces and sessions (your current
        session only holds recent messages). Use it when he refers to something from before ("what did we
        decide about…", "that file you made last week"). `space` narrows to one Space (e.g. MATH9100).
        Returns dated snippets with the Space and message id."""
        return search(store(), query, space, limit)

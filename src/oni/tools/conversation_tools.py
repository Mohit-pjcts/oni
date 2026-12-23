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
WHOLE = 12_000
PER_TERM = 200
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
    found: dict[int, dict] = {}
    weight: dict[str, float] = {}
    for term in terms:
        rows = store.stream(limit=PER_TERM, space=space or None, query=term)
        weight[term] = 1 / max(1, len(rows))  # a word he uses all the time says little about which message is meant
        found.update((row["id"], row) for row in rows)
    # counted in the text itself: of a common word only the newest messages were fetched, and an older one that has every word lost to them
    hits = {i: (sum(w for t, w in weight.items() if t in row["content"].lower()), row) for i, row in found.items()}
    if not hits:
        where = f" in {space}" if space else ""
        return f"No earlier messages{where} mention {query!r}."
    ranked = sorted(hits.values(), key=lambda h: (h[0], h[1]["id"]), reverse=True)[: max(1, min(limit, 30))]
    lines = []
    for _, row in ranked:
        lines.append(f"- [{_label(row)}] {_snippet(row['content'], terms)}")
    of = f" of {len(hits)}" if len(hits) > len(lines) else ""
    return f"{len(lines)}{of} earlier messages (best matches first; pass `message` to read one whole):\n" + "\n".join(lines)


def _label(row: dict) -> str:
    when = datetime.fromtimestamp(row["created_at"]).strftime("%Y-%m-%d %H:%M")
    return f"{when} · {row['space']} · {'Mohit' if row['role'] == 'user' else 'Oni'} · msg {row['id']}"


def read(store: ThreadStore, message: int) -> str:
    """One message whole, between the one before and the one after it in its Space."""
    upto = store.stream(before=message + 1, limit=1)
    if not upto or upto[-1]["id"] != message:
        return f"Error: there is no message {message} in the Stream."
    row = upto[-1]
    around = [*store.stream(before=message, limit=1, space=row["space"]), row, *store.stream(after=message, limit=1, space=row["space"])]
    parts = []
    for r in around:
        most = WHOLE if r is row else SNIPPET
        cut = f"… ({len(r['content']) - most} more characters)" if len(r["content"]) > most else ""
        parts.append(f"[{_label(r)}]\n{r['content'][:most]}{cut}")
    return "\n\n".join(parts)


def register(server: MCPServer, ctx: ToolContext) -> None:
    opened: list[ThreadStore] = []  # opened on first use, so listing the tools never touches the database

    def store() -> ThreadStore:
        if not opened:
            opened.append(ThreadStore(ctx.settings.db_path("threads.sqlite")))
        return opened[0]

    @server.tool()
    def search_conversations(query: str = "", space: str = "", limit: int = MAX_RESULTS, message: int = 0) -> str:
        """Search everything Mohit and you said earlier, across all Spaces and sessions (your current
        session only holds recent messages). Use it when he refers to something from before ("what did we
        decide about…", "that file you made last week"). `space` narrows to one Space (e.g. MATH9100).
        Returns dated snippets with the Space and message id; call again with only `message` (that id) to read one whole."""
        return read(store(), message) if message else search(store(), query, space, limit)

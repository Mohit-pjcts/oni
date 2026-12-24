"""The Vault as a graph (notes = nodes, [[wikilinks]] = edges) for the dashboard's Vault pane.

Read-only and cheap: one pass over the Markdown files, cached until a note is added, removed or edited.
Unresolved links (to notes that don't exist) are dropped, the way Obsidian's graph hides them by default.
"""

from __future__ import annotations

import re
from typing import Any

from oni.vault import Vault

# [[Target]], [[Target|alias]], [[Target#Heading]], [[Target^block]], and ![[embed]]: all link to Target.
_WIKILINK = re.compile(r"!?\[\[([^\]|#^]+)")


class VaultGraph:
    """Builds and caches the graph for one Vault."""

    def __init__(self, vault: Vault) -> None:
        self.vault = vault
        self._key: tuple[int, int] | None = None
        self._graph: dict[str, Any] = {"version": "0-0", "root": str(vault.root), "nodes": [], "links": []}

    def get(self) -> dict[str, Any]:
        notes = self.vault.iter_notes()
        stats = []
        for p in notes:
            try:
                stats.append(p.stat().st_mtime_ns)
            except OSError:
                continue
        key = (len(stats), max(stats, default=0))
        if key != self._key:
            self._graph = self._build(notes)
            self._graph["version"] = f"{key[0]}-{key[1]}"
            self._key = key
        return self._graph

    def _build(self, notes: list) -> dict[str, Any]:
        root = self.vault.root
        rels = [str(p.relative_to(root)) for p in notes]
        index = {rel: i for i, rel in enumerate(rels)}
        by_stem: dict[str, int] = {}
        for i, rel in sorted(enumerate(rels), key=lambda t: (len(t[1]), t[1])):  # shortest path wins, like Obsidian
            by_stem.setdefault(notes[i].stem.lower(), i)

        def target(raw: str) -> int | None:
            raw = raw.strip()
            if not raw:
                return None
            for cand in (raw, raw + ".md"):
                if cand in index:
                    return index[cand]
            return by_stem.get(raw.removesuffix(".md").rsplit("/", 1)[-1].lower())

        edges: set[tuple[int, int]] = set()
        sizes = [0] * len(notes)  # characters of text: how wide a note's building stands in the City
        for i, path in enumerate(notes):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            sizes[i] = len(text)
            for raw in _WIKILINK.findall(text):
                j = target(raw)
                if j is not None and j != i:
                    edges.add((min(i, j), max(i, j)))  # undirected: Obsidian draws one line per pair

        degree = [0] * len(notes)
        for a, b in edges:
            degree[a] += 1
            degree[b] += 1
        nodes = [
            {"id": rel, "title": notes[i].stem, "folder": rel.split("/", 1)[0] if "/" in rel else "", "degree": degree[i], "size": sizes[i]}
            for i, rel in enumerate(rels)
        ]
        return {"root": str(root), "nodes": nodes, "links": sorted([a, b] for a, b in edges)}

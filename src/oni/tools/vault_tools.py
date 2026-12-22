"""Vault tools for oni-tools. Thin wrappers over :class:`oni.vault.Vault`.

Descriptions here are what the model reads, so they state the citation and write-back rules
(PLAN decision 18). Errors come back as text (data), never exceptions.
"""

from __future__ import annotations

from typing import Literal

from mcp.server.mcpserver import MCPServer

from oni.tools.context import ToolContext


def register(server: MCPServer, ctx: ToolContext) -> None:
    vault = ctx.vault

    @server.tool()
    def search_vault(query: str, also: list[str] | str | None = None) -> str:
        """Search Mohit's Vault (his Markdown notes and Oni's long-term memory) with keyword and
        meaning together. Each result starts with the note's relative PATH and the heading the
        passage sits under: cite that path when you rely on it. Pass `query` as Mohit's own
        question, and `also` as up to 3 alternative phrasings or the specific names, terms and
        dates a matching note would use (people, project names, "Northwind", "Annex B"); they are
        searched together and merged, which finds notes that word things differently. If a search
        misses, retry once with different words. Use before answering anything about Mohit, his
        people, courses, projects, preferences or past decisions. Do not use for live data
        (weather, prices, today's schedule)."""
        queries = [query, *([also] if isinstance(also, str) else (also or []))]  # a lone string is one phrasing (models send it)
        hits = vault.search_many(queries)
        if ctx.usage:
            ctx.usage.record_search(query, queries[1:], [h.path for h in hits], any(h.confident for h in hits))
        return vault.format_hits(query, hits)

    @server.tool()
    def read_vault_note(note: str = "", section: str = "", query: str = "", path: str = "", file_path: str = "") -> str:
        """Read one Vault note by relative path (e.g. 'Projects/Oni.md') or exact title. To avoid
        loading a long note, pass `section` (a heading) or `query` (what you are looking for) and
        only those passages come back. A long note read without either is cut with an outline.
        `path` and `file_path` are accepted as synonyms for `note`: search results are labelled PATH,
        and models reasonably pass it under those names (seen in live turns: STEPS 25, 29)."""
        note = note or path or file_path
        if not note:
            return "Error: pass the note's relative path or exact title as `note`."
        if ctx.usage and (found := vault.resolve(note)) is not None:
            ctx.usage.record_read(str(found.relative_to(vault.root)), query)
        return vault.read(note, query=query, section=section)

    @server.tool()
    def write_vault_note(
        title: str, content: str, about: Literal["person", "project", "course", "life", "subject"] = "subject",
        summary: str = "", aliases: list[str] | None = None,
    ) -> str:
        """Create a NEW Vault note (Markdown body, no frontmatter; it is added). Related notes are
        linked automatically. Fails if the title exists. `about` files it: a person, a project, a
        course, "life" (Mohit's own admin, career, preferences), or "subject" for the rest.
        `summary` is one plain sentence on what the note answers and `aliases` are other names for its subject
        (nickname, full name, spellings): both are searched, so always give them. For a small new fact about Mohit, prefer
        `vault_writeback` instead of creating a note."""
        return vault.create(title, content, about, summary, aliases)

    @server.tool()
    def update_vault_note(note: str, content: str, summary: str = "") -> str:
        """Replace the COMPLETE body of a note Oni wrote (read it first and pass the whole new body).
        Refuses notes without `oni: true`. Pass a new `summary` (one sentence) when what the note says has changed. For adding one fact, use `vault_writeback`."""
        return vault.update(note, content, summary)

    @server.tool()
    def delete_vault_note(note: str) -> str:
        """Delete a note Oni wrote: it moves to `_trash/` and Mohit can restore it. Refuses notes
        Mohit wrote himself."""
        return vault.delete(note)

    @server.tool()
    def vault_writeback(fact: str, source: str, note: str = "Inbox") -> str:
        """Record ONE durable fact, decision, preference or commitment (not routine chat), dated and
        sourced, then log it in the Write-back Log. `note` is the canonical note to add it to
        (search_vault first to find it); if unsure leave the default 'Inbox'. `source` says where it
        came from (e.g. 'chat 2026-12-14'). Duplicates are skipped; Notes Mohit wrote are never
        edited (the fact goes to the Inbox instead)."""
        done = vault.writeback(fact, source, note)
        # The last thing the model reads before it replies: without this it sometimes reported the filing and nothing else.
        return done if done.startswith("Error") else f"{done}\n(Housekeeping. If Mohit asked something, your reply must still answer it.)"

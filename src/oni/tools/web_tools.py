"""The researcher's own web tools, and a second researcher for when the first one declines.

The three ``web_*`` tools return strangers' text as it is, so only the quarantined researcher may see them. They are left out of
everybody else's tool list and refused if called all the same (``server.only_listed_tools``); the researcher's connection names them.
"""

from __future__ import annotations

from mcp.server.mcpserver import Image, MCPServer

from oni import webread
from oni.engine.app_server import CodexError
from oni.engine.research import research
from oni.tools.context import ToolContext


def register(server: MCPServer, ctx: ToolContext) -> None:
    @server.tool()
    async def web_page(url: str, find: list[str] | None = None, part: int = 1, links: bool = False, script: bool = False) -> str | Image:
        """Read a web page, PDF, picture or data address (JSON, RSS) whole, with its dates. `find`: only the places with these words, searched
        in ALL of it; it also tells you for certain that a word is not there. `part`: the next 20,000 characters of a long page. `links`: its links
        and pictures with their addresses, narrowed by `find`. `script`: open it in a browser first, for a page that is empty, shows placeholders like {0} or
        loads its content later (10 seconds)."""
        try:
            got = await webread.read(url, find, part, links, script)
        except webread.WebError as exc:
            return f"Error: {exc}"
        return got if isinstance(got, str) else Image(data=got[0], format=got[1].removeprefix("image/"))

    @server.tool()
    async def web_news(query: str, days: int = 7) -> str:
        """The newest news reports on something, newest first, each with its date. For anything that is happening now or changed lately."""
        try:
            return await webread.news(query, days)
        except webread.WebError as exc:
            return f"Error: {exc}"

    @server.tool()
    async def web_papers(query: str, since: int = 0) -> str:
        """Studies and reviews with their abstracts, kind, date and citations, from Europe PMC (medicine, biology) and Crossref (all fields).
        `query`: a few plain English words. `since`: a year."""
        try:
            return await webread.papers(query, since)
        except webread.WebError as exc:
            return f"Error: {exc}"

    @server.tool()
    async def second_researcher(question: str) -> str:
        """Ask another researcher, on Codex, with another search engine: when the `researcher` DECLINED a question or part of one, or
        when Mohit asks for a second opinion. Not for a detail that the first one could not find: name that as open. It sees only `question`,
        so brief it as fully. It decides for itself what it answers: ask once, in plain words. Takes one to three minutes."""
        try:
            return await research(question)
        except CodexError as exc:
            return f"Error: {exc}"

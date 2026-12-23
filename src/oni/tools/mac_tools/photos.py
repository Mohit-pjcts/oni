"""Apple's Photos app: search, and export one item into the Media Library.

The search is Photos' own ``search for <text>``, which matches people, places, objects and dates like the app's search
field. Going through ``media items`` is slow in a large library. UNVERIFIED against the real app: the first call opens
macOS's Automation question, which needs Mohit's own click.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from oni.tools.mac_tools.commands import run_osascript

_PHOTOS_SEARCH = """
on run argv
    set theQuery to item 1 of argv
    tell application "Photos"
        set foundItems to search for theQuery
        set output to ""
        set cnt to 0
        repeat with m in foundItems
            if cnt > 30 then exit repeat -- one more than is shown, to know that there are more
            set output to output & (id of m) & "|" & (filename of m) & "|" & ((date of m) as string) & "\n"
            set cnt to cnt + 1
        end repeat
        return output
    end tell
end run
"""

_PHOTOS_EXPORT_BY_ID = """
on run argv
    set theId to item 1 of argv
    set exportPath to item 2 of argv
    tell application "Photos"
        set theItem to media item id theId
        export {theItem} to POSIX file exportPath
    end tell
    return "Exported"
end run
"""


def photos_search(query: str) -> str:
    """Search Photos.app by text (Photos' own built-in search — matches
    people/places/objects/dates the way the app's own search bar does).
    Read-only; lists up to 30 matching items' id/filename/date. Use
    photos_export with an id from these results to actually export one
    into the workspace so it can be viewed.

    Args:
        query: Search text (e.g. "beach 2023", "dog", "Ingrid").
    """
    found = run_osascript(_PHOTOS_SEARCH, [query], empty_ok=True)
    if not found:
        return f"Photos found nothing for {query!r}. Its search knows people, places, things and dates: try one plain word."
    rows = found.splitlines()
    return "\n".join(rows[:30]) + ("\n(More than 30 match: search for something narrower.)" if len(rows) > 30 else "")


def register_export(server, ctx) -> None:
    """``photos_export`` needs the Media Library, so unlike the other Mac tools it is made when the server is."""

    @server.tool()
    async def photos_export(item_id: str, filename: str = "") -> str:
        """Export a Photos.app item (an id from photos_search) into the Media Library and return its
        path, so it can be viewed or attached to other work.

        Args:
            item_id: A Photos item id, from photos_search's output.
            filename: Optional name to save it as (e.g. "beach.jpg"); only the final path component is used.
        """
        name = Path(filename).name or "photo.jpg"
        with tempfile.TemporaryDirectory(prefix="oni-photos-") as tmp:
            target = Path(tmp) / name
            result = await asyncio.to_thread(run_osascript, _PHOTOS_EXPORT_BY_ID, [item_id, str(target)])
            if result.startswith("Error:"):
                return result
            if not target.is_file():
                return f"Error: Photos exported nothing for item {item_id!r}."
            item = ctx.media.adopt("image", name, target, engine="photos", photos_item_id=item_id)
        return f"Exported to the Media Library: {item.path}"

"""HTTP API for the Media Library. Loopback-only: it lists local file paths."""

from __future__ import annotations

import mimetypes

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from oni.local_only import LOCAL
from oni.media import MediaLibrary


def build_media_router(media: MediaLibrary) -> APIRouter:
    api = APIRouter()

    @api.get("/media", dependencies=LOCAL)
    async def list_media(kind: str | None = None, space: str | None = None, limit: int = Query(50, ge=1, le=200)):
        return [{"path": str(i.path), "kind": i.kind, **i.meta} for i in media.list(kind, limit, space)]

    @api.get("/media/file", dependencies=LOCAL)
    async def media_file(path: str, download: bool = False):
        found = media.find(path)
        if found is None:
            raise HTTPException(404, "no such media file")
        kind = mimetypes.guess_type(found.name)[0] or ""
        # The page and its API share this origin. A generated file must never become a page of it, so only pictures, sound and
        # video open in place, and even those may run nothing (an SVG is a document that can carry script).
        shown = kind.startswith(("image/", "audio/", "video/")) and not download
        return FileResponse(found, media_type=kind if shown else "application/octet-stream", filename=found.name,
                            content_disposition_type="inline" if shown else "attachment",
                            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox", "X-Content-Type-Options": "nosniff"})

    return api

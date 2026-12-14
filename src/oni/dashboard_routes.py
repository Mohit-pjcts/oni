"""Endpoints that exist for the dashboard's tabs: the Conversation trace, Journal, Calendar, Cost, file uploads and
dictation.

Kept out of ``server.py`` so that file stays the API's index. Everything here is loopback-only
(:func:`oni.local_only.require_local_client`): the trace exposes full tool I/O, the Journal and Calendar read personal
Vault notes, uploads write to disk and dictation spends ElevenLabs credits. The Vault is the only store behind the
Journal and Calendar, so editing a note in Obsidian changes the dashboard with no sync step.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from oni import calendar_store, diary_store, stage_history
from oni.config import Settings
from oni.local_only import require_local_client
from oni.tools.elevenlabs_tools import ElevenLabs, ElevenLabsError
from oni.trace_store import TraceStore
from oni.usage import UsageTracker

ALLOWED_IMAGE_MIME = {"image/jpeg", "image/png", "image/gif", "image/webp"}
ALLOWED_DOCUMENT_EXT = {".txt", ".md", ".csv", ".json"}
MAX_IMAGE_BYTES = 10_000_000
MAX_DOCUMENT_BYTES = 2_000_000
MAX_AUDIO_BYTES = 25_000_000
FILE_FIELD = File(...)  # one module-level default, the idiom ruff's B008 asks for
ATTACHMENT_MARKER = "[Attached files"  # the server appends this to a turn's prompt; the dashboard hides it on reload


class DiaryWrite(BaseModel):
    content: str
    date: str | None = None


class CalendarEventIn(BaseModel):
    title: str
    date: str
    kind: str = "deadline"
    course: str = ""
    start_time: str | None = None
    end_time: str | None = None
    end_date: str | None = None
    location: str | None = None
    weight: str | None = None


class CalendarEventPatch(BaseModel):
    """Only the fields present change (``exclude_unset``), so ``start_time: null`` clears a time."""

    title: str | None = None
    date: str | None = None
    kind: str | None = None
    course: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    end_date: str | None = None
    location: str | None = None
    weight: str | None = None


def uploads_dir(settings: Settings) -> Path:
    return settings.data_dir / "uploads"


def attachment_note(settings: Settings, paths: list[str]) -> str:
    """The sentence appended to a prompt so the model can open what was attached. Only files under the uploads folder
    count: a client cannot point a turn at an arbitrary path."""
    root = uploads_dir(settings).resolve()
    kept = []
    for raw in paths[:5]:
        p = Path(raw).resolve()
        if p.is_file() and p.is_relative_to(root):
            kept.append(str(p))
    if not kept:
        return ""
    return f"\n\n{ATTACHMENT_MARKER} (open them with the Read tool): " + "; ".join(kept) + "]"


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^\w.\-]+", "_", Path(name).name).strip("._")
    return cleaned[-80:] or "file"


def build_router(settings: Settings, trace: TraceStore, usage: UsageTracker, transport: Callable[[], httpx.AsyncBaseTransport | None] = lambda: None) -> APIRouter:
    router = APIRouter(dependencies=[Depends(require_local_client)])

    # ---- Conversation: one thread's full trace ------------------------------------------------
    @router.get("/history/trace")
    async def thread_trace(thread_id: str, limit: int = Query(30, ge=1, le=200), before: int | None = Query(None, ge=0)):
        page = trace.thread_trace(thread_id, limit, before)
        stage_history.attach_onstage(page["turns"])  # an Onstage call shows its journal entry in the conversation
        return page

    # ---- Journal: one Note per day under Diary/ in the Vault ---------------------------------
    def entry(e: diary_store.DiaryEntry) -> dict[str, Any]:
        return {"date": e.entry_date, "content": e.content, "created_at": e.created_at, "updated_at": e.updated_at}

    def parse_day(raw: str) -> date:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            raise HTTPException(400, f"Invalid date '{raw}'") from None

    @router.get("/diary")
    async def diary_list():
        return {"entries": [entry(e) for e in diary_store.list_diary_entries()]}

    @router.post("/diary")
    async def diary_write(body: DiaryWrite):
        return entry(diary_store.write_diary_entry(body.content, parse_day(body.date) if body.date else None))

    @router.delete("/diary/{entry_date}")
    async def diary_delete(entry_date: str):
        if not diary_store.delete_diary_entry(parse_day(entry_date)):
            raise HTTPException(404, f"No diary entry for {entry_date}")
        return {"deleted": True}

    # ---- Calendar: parsed fresh from the Vault's timetable / deadline notes -------------------
    async def calendar_edit(fn: Any, *args: Any) -> dict[str, Any]:
        try:
            return dataclasses.asdict(await asyncio.to_thread(fn, *args))
        except calendar_store.CalendarEditError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/calendar")
    async def calendar_get():
        return (await asyncio.to_thread(calendar_store.load_calendar)).to_json()

    @router.post("/calendar/events")
    async def calendar_add(body: CalendarEventIn):
        return await calendar_edit(lambda: calendar_store.add_events([body.model_dump()])[0])

    @router.patch("/calendar/events")
    async def calendar_patch(id: str, body: CalendarEventPatch):
        return await calendar_edit(calendar_store.update_event, id, body.model_dump(exclude_unset=True))

    @router.delete("/calendar/events")
    async def calendar_delete(id: str):
        return await calendar_edit(calendar_store.delete_event, id)

    # ---- Cost: what the turns would cost at API prices, plus the subscription window ---------
    @router.get("/cost")
    async def cost():
        def window(w: dict[str, Any]) -> dict[str, Any]:
            return {"run_count": w["turns"], "total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0,
                    "total_cost": w["usd"], "prompt_cost": 0, "completion_cost": 0, "stale": False,
                    "no_data": w["turns"] == 0, "read_at": None}

        windows = trace.cost_windows()
        snap = usage.snapshot
        limited = None
        if snap.limited:
            reset = None if snap.resets_at is None else datetime.fromtimestamp(snap.resets_at, UTC).isoformat()
            wait = None if snap.resets_at is None else max(0, int(snap.resets_at - datetime.now(UTC).timestamp()))
            limited = {"message": "Claude subscription limit reached.", "retry_after_seconds": wait, "reset_at": reset}
        return {"project": "Oni (subscription: figures are API-price equivalents, not charges)",
                "windows": {k: window(v) for k, v in windows.items()}, "rate_limited": limited,
                "subscription": {"five_hour": snap.five_hour, "seven_day": snap.seven_day, "status": snap.status}}

    # ---- uploads (attached to a turn through its `attachments` list) -----------------------------
    @router.post("/uploads")
    async def upload(file: UploadFile = FILE_FIELD):
        if not file.filename:
            raise HTTPException(400, "missing filename")
        ext = ("." + file.filename.rsplit(".", 1)[-1].lower()) if "." in file.filename else ""
        mime = file.content_type or ""
        is_image, is_document = mime in ALLOWED_IMAGE_MIME, ext in ALLOWED_DOCUMENT_EXT
        if not is_image and not is_document:
            raise HTTPException(415, f"unsupported file type '{ext or mime}': images (png, jpeg, gif, webp) and txt, md, csv, json")
        cap = MAX_IMAGE_BYTES if is_image else MAX_DOCUMENT_BYTES
        raw = await file.read(cap + 1)
        if not raw:
            raise HTTPException(400, "empty file")
        if len(raw) > cap:
            raise HTTPException(413, f"file exceeds {cap} bytes")
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        target = uploads_dir(settings) / day / f"{uuid.uuid4().hex[:8]}_{_safe_name(file.filename)}"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return {"id": target.stem, "path": str(target), "filename": file.filename,
                "mime_type": mime or "application/octet-stream", "size": len(raw), "kind": "image" if is_image else "document"}

    # ---- dictation: record in the browser, ElevenLabs Scribe turns it into the prompt ------------
    @router.post("/voice/transcribe")
    async def transcribe(file: UploadFile = FILE_FIELD):
        raw = await file.read(MAX_AUDIO_BYTES + 1)
        if not raw or len(raw) > MAX_AUDIO_BYTES:
            raise HTTPException(400 if not raw else 413, "empty audio" if not raw else "audio too long")
        with tempfile.TemporaryDirectory(prefix="oni-dictation-") as tmp:
            path = Path(tmp) / _safe_name(file.filename or "utterance.webm")
            path.write_bytes(raw)
            try:
                data = await ElevenLabs(transport()).transcribe(path)
            except ElevenLabsError as exc:
                raise HTTPException(502, str(exc)) from exc
        return {"text": str(data.get("text", "")).strip()}

    return router


__all__ = ["ATTACHMENT_MARKER", "attachment_note", "build_router"]

"""Endpoints that exist for the dashboard's tabs: the Conversation trace, Journal, Calendar, scheduled tasks, Cost and file uploads.

Everything here is loopback-only (:func:`oni.local_only.require_local_client`): the trace exposes full tool I/O, the Journal
and Calendar read personal Vault notes, uploads write to disk. The Vault is the only store behind the Journal and Calendar,
so editing a note in Obsidian changes the dashboard with no sync step.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict

from oni import calendar_store, caps, choice, diary_store, stage_history
from oni.config import Settings
from oni.limits import Limits
from oni.local_only import require_local_client
from oni.scheduled_tasks import TaskStore
from oni.spend import Ledger
from oni.token_log import TokenLog
from oni.trace_store import TraceStore
from oni.usage import UsageTracker

ALLOWED_IMAGE_MIME = {"image/jpeg", "image/png", "image/gif", "image/webp"}
ALLOWED_DOCUMENT_EXT = {".txt", ".md", ".csv", ".json"}
MAX_IMAGE_BYTES = 10_000_000
MAX_DOCUMENT_BYTES = 2_000_000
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


class CapsPatch(BaseModel):
    """What is left out stays as it is."""

    model_config = ConfigDict(extra="forbid")
    claude_five_hour: bool | None = None
    claude_week: bool | None = None
    codex: bool | None = None
    elevenlabs: bool | None = None
    runpod: bool | None = None


class ModelPatch(BaseModel):
    """What is left out stays as it is."""

    model: str | None = None
    effort: choice.Effort | None = None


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


def build_dashboard_router(settings: Settings, trace: TraceStore, usage: UsageTracker, tokens: TokenLog) -> APIRouter:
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

    # ---- Scheduled tasks: what Oni was asked to do at a set time (oni.scheduled_tasks) ----------
    # Reading and cancelling only. A new one is made by asking Oni, and what it does when it fires still passes the gate.
    tasks = TaskStore(settings.db_path("scheduled_tasks.sqlite"))

    @router.get("/tasks")
    async def scheduled_tasks(past: int = Query(20, ge=0, le=100)):
        """What is still to come (soonest first), what is running, and the latest ones that are over."""
        return {"pending": [t.to_dict() for t in tasks.pending()], "running": [t.to_dict() for t in tasks.running()],
                "past": [t.to_dict() for t in tasks.recent(past)]}

    @router.delete("/tasks/{task_id}")
    async def cancel_task(task_id: str):
        """The same as Oni's own ``cancel_scheduled_task``: a repeating task that is running finishes this run and does not
        come back. The row stays, so the task is still listed as cancelled."""
        if (task := tasks.cancel(task_id)) is not None:
            return task.to_dict()
        if (task := tasks.get(task_id)) is None:
            raise HTTPException(404, "unknown task")
        raise HTTPException(409, "this task is running now: stop it in Chat" if task.status == "running" else "this task is already over")

    # ---- Cost: what is left of each subscription and credit balance (oni.limits) ----------------
    limits = Limits(usage, Ledger(settings.db_path("spend.sqlite")), settings.runpod_monthly_cap_usd)

    @router.get("/cost")
    async def cost(fresh: bool = False):
        return await limits.read(fresh) | {"caps": caps.load(settings.data_dir)}

    @router.put("/cost/caps")
    async def switch_caps(body: CapsPatch):
        """Switch Oni's own limits on or off (oni.caps). Counts from the next decision; a pod that runs keeps running."""
        return caps.switch(settings.data_dir, body.model_dump(exclude_none=True))

    @router.get("/cost/use")
    async def cost_use():
        """What took from the limits: Oni's own tokens by kind of work and by Space (oni.token_log)."""
        return await asyncio.to_thread(tokens.report)

    # ---- which model answers, and with how much effort (oni.choice) ------------------------------
    def model_choice() -> dict[str, Any]:
        now = choice.load(settings.data_dir)
        models = choice.MODELS if now.model in choice.MODELS else {now.model: now.model} | choice.MODELS  # one set in .env
        return {"model": now.model, "effort": now.effort, "efforts": choice.EFFORTS,
                "models": [{"id": k, "name": v} for k, v in models.items()]}

    @router.get("/model")
    async def read_model():
        return model_choice()

    @router.put("/model")
    async def set_model(body: ModelPatch):
        """Counts from the next message: a turn that is running keeps the model it started with."""
        now = choice.load(settings.data_dir)
        if body.model is not None and body.model not in choice.MODELS and body.model != now.model:
            raise HTTPException(422, f"unknown model {body.model!r}: choose one of {', '.join(choice.MODELS)}")
        choice.save(settings.data_dir, choice.Choice(body.model or now.model, body.effort or now.effort))
        return model_choice()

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

    return router


__all__ = ["ATTACHMENT_MARKER", "attachment_note", "build_dashboard_router"]

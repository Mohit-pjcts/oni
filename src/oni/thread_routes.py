"""HTTP API for one thread at a time: its messages, its turns, the approvals a turn waits for, and the record of past turns.

The dashboard talks through the Stream (``stream_routes.py``). These endpoints are the layer below it: a turn runs detached on
a thread and streams its :class:`~oni.events.Event` objects over SSE. Whatever shows full tool I/O is loopback-only.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from oni.approvals import ApprovalBroker
from oni.config import Settings
from oni.dashboard_routes import attachment_note
from oni.engine.base import TurnRequest
from oni.local_only import LOCAL
from oni.threads import ThreadStore
from oni.trace_store import TraceStore
from oni.turns import Busy, TurnManager


class NewThread(BaseModel):
    title: str = "New thread"
    project_id: str | None = None


class RenameThread(BaseModel):
    title: str


class NewTurn(BaseModel):
    prompt: str
    model: str | None = None
    background: bool = False
    attachments: list[str] = []  # absolute paths returned by POST /uploads


class ApprovalAnswer(BaseModel):
    approved: bool


def sse(events):
    async def gen():
        async for event in events:
            yield {"event": event.type, "data": json.dumps({"data": event.data, "ts": event.ts})}

    return EventSourceResponse(gen())


def build_thread_router(settings: Settings, threads: ThreadStore, turns: TurnManager, approvals: ApprovalBroker,
                        trace: TraceStore) -> APIRouter:
    api = APIRouter()

    def thread_or_404(thread_id: str):
        t = threads.get(thread_id)
        if t is None:
            raise HTTPException(404, "unknown thread")
        return t

    # ---- threads --------------------------------------------------------------------
    @api.get("/threads")
    async def list_threads():
        return [t.__dict__ | {"running": turns.is_running(t.id)} for t in threads.list() if t.kind == "chat"]  # briefs, automations and memory passes are not chats

    @api.post("/threads", status_code=201)
    async def create_thread(body: NewThread):
        return threads.create(body.title, body.project_id).__dict__

    @api.patch("/threads/{thread_id}")
    async def rename_thread(thread_id: str, body: RenameThread):
        thread_or_404(thread_id)
        threads.rename(thread_id, body.title)
        return threads.get(thread_id).__dict__

    @api.delete("/threads/{thread_id}", status_code=204)
    async def delete_thread(thread_id: str):
        thread_or_404(thread_id)
        if turns.is_running(thread_id):
            raise HTTPException(409, "stop the running turn first")
        threads.delete(thread_id)

    @api.get("/threads/{thread_id}/messages")
    async def thread_messages(thread_id: str, limit: int | None = Query(None, ge=1, le=1000)):
        thread_or_404(thread_id)
        return [m.__dict__ for m in threads.messages(thread_id, limit)]

    # ---- turns ----------------------------------------------------------------------
    @api.post("/threads/{thread_id}/turns")
    async def start_turn(thread_id: str, body: NewTurn):
        """Start a turn and stream its events. The turn keeps running if the client disconnects;
        reattach with ``GET /threads/{id}/events``."""
        thread_or_404(thread_id)
        if not body.prompt.strip():
            raise HTTPException(422, "prompt is empty")
        try:
            prompt = body.prompt + attachment_note(settings, body.attachments)
            run = turns.start(TurnRequest(thread_id, prompt, body.model, body.background))
        except Busy:
            raise HTTPException(409, "a turn is already running on this thread") from None
        return sse(run.stream(0))

    @api.get("/threads/{thread_id}/events")
    async def attach(thread_id: str, from_index: int = Query(0, ge=0, alias="from")):
        """Reattach to the latest turn of a thread: replay from ``from``, then follow live."""
        thread_or_404(thread_id)
        run = turns.run_for(thread_id)
        if run is None:
            raise HTTPException(404, "no turn has run on this thread")
        return sse(run.stream(from_index))

    @api.post("/threads/{thread_id}/stop")
    async def stop_turn(thread_id: str):
        thread_or_404(thread_id)
        return {"stopped": await turns.stop(thread_id)}

    # ---- approvals ------------------------------------------------------------------
    @api.get("/approvals")
    async def pending_approvals():
        return [{"id": a.id, "thread_id": a.thread_id, "tool": a.tool, "input": a.input, "reason": a.reason}
                for a in approvals.pending()]

    @api.post("/approvals/{approval_id}")
    async def answer_approval(approval_id: str, body: ApprovalAnswer):
        if not approvals.resolve(approval_id, body.approved):
            raise HTTPException(404, "unknown or already resolved approval")
        return {"resolved": True, "approved": body.approved}

    # ---- history (full tool I/O: loopback-only) ----------------------------------------
    @api.get("/history/turns", dependencies=LOCAL)
    async def history_turns(thread_id: str | None = None, limit: int = Query(50, ge=1, le=200)):
        titles = {t.id: t.title for t in threads.list()}
        return [{**t, "thread_title": titles.get(t["thread_id"], "(deleted thread)")} for t in trace.turns(thread_id, limit)]

    @api.get("/history/trace/{turn_id}", dependencies=LOCAL)
    async def history_trace(turn_id: str):
        found = trace.turn(turn_id)
        if found is None:
            raise HTTPException(404, "no such turn")
        return found

    return api

"""HTTP API for the Stream and Spaces (spaces plan, step S4).

Loopback-only: the Stream carries Mohit's whole conversation and full tool I/O, and the Space and
trust controls change what Oni may do. Phone and Talk reach the Stream through their own endpoints.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from oni import stage_history
from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.dashboard_routes import attachment_note
from oni.local_only import require_local_client
from oni.router import SpaceRouter
from oni.spaces import NO_SPACE, SpaceRegistry, add_trusted
from oni.stream import CHANNELS, SpaceStream
from oni.threads import ThreadStore
from oni.trace_store import TraceStore
from oni.trusted import TrustedLedger

ACTIVE_WINDOW = 3600  # a Space used in the last hour gets a tab


class Send(BaseModel):
    text: str
    space: str | None = None  # pinned: typed in a Space tab or the chip was set
    channel: str = "dashboard"
    attachments: list[str] = []  # paths returned by POST /uploads


class Draft(BaseModel):
    text: str = ""


class Correct(BaseModel):
    space: str


class NewSpace(BaseModel):
    name: str
    description: str = ""
    aliases: list[str] = []
    files: str | None = None


class SpacePatch(BaseModel):
    status: str


class Trust(BaseModel):
    kind: str  # site | sender
    value: str


class Decline(BaseModel):
    name: str


def build_stream_router(stream: SpaceStream, router: SpaceRouter, spaces: SpaceRegistry, threads: ThreadStore,
                        engine: Any, trace: TraceStore | None, trusted: TrustedLedger, vault_log=None,
                        approvals: ApprovalBroker | None = None) -> APIRouter:
    api = APIRouter(dependencies=[Depends(require_local_client)])

    def space_or_404(sid: str):
        found = spaces.get(sid)
        if found is None:
            raise HTTPException(404, "unknown space")
        return found

    def space_state(sid: str) -> dict[str, Any]:
        session = threads.open_session(sid)
        queued = stream.queued().get(sid, [])
        last = threads.stream(space=sid, limit=1)
        return {
            "running": any(q["running"] for q in queued),
            "queued": sum(1 for q in queued if not q["running"]),
            "tainted": session.taint_reasons if session else [],
            "session": session.id if session else None,
            "context_tokens": (session.context_tokens - session.base_tokens) if session else 0,
            "last_at": last[0]["created_at"] if last else None,
        }

    # ---- Spaces ---------------------------------------------------------------------------------

    @api.get("/spaces")
    async def list_spaces():
        now = time.time()
        out = []
        for s in spaces.list():
            state = space_state(s.id)
            out.append({**s.to_dict(), **state, "examples": len(router.examples(s.id)),
                        "recent": bool(state["last_at"] and now - state["last_at"] < ACTIVE_WINDOW)})
        none = space_state(NO_SPACE)
        return {"spaces": out, "none": none}

    @api.post("/spaces", status_code=201)
    async def create_space(body: NewSpace):
        try:
            created = spaces.create(body.name, body.description, body.aliases, body.files)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if vault_log:
            vault_log(f"created the Space [[{created.id}]] at Mohit's request.")
        stream.publish("space_created", created.id, created.to_dict())
        return created.to_dict()

    @api.post("/spaces/decline", status_code=204)
    async def decline_space(body: Decline):
        router.decline(body.name)

    @api.patch("/spaces/{sid}")
    async def patch_space(sid: str, body: SpacePatch):
        found = space_or_404(sid)
        try:
            updated = spaces.set_status(found.id, body.status)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if body.status == "archived":
            await stream.close_space(found.id)
        stream.publish("space_updated", found.id, updated.to_dict())
        return updated.to_dict()

    @api.post("/spaces/{sid}/stop")
    async def stop_space(sid: str):
        return {"stopped": await stream.stop(NO_SPACE if sid == NO_SPACE else space_or_404(sid).id)}

    @api.post("/spaces/{sid}/untaint")
    async def untaint(sid: str):
        """Mohit's click: this session's content is fine. Releases approvals held only by taint (sends still ask)."""
        key = NO_SPACE if sid == NO_SPACE else space_or_404(sid).id
        session = threads.open_session(key)
        if session is None:
            return {"released": 0}
        released = engine.untaint(session.id) if hasattr(engine, "untaint") else 0
        threads.clear_taint(session.id)
        stream.publish("untainted", key, {"released": released})
        return {"released": released}

    @api.get("/spaces/{sid}/examples")
    async def examples(sid: str):
        key = NO_SPACE if sid == NO_SPACE else space_or_404(sid).id
        return [{"id": e.id, "text": e.text, "source": e.source, "created_at": e.created_at} for e in router.examples(key)]

    @api.delete("/router/examples/{example_id}", status_code=204)
    async def forget_example(example_id: int):
        if not router.forget(example_id):
            raise HTTPException(404, "unknown example")

    @api.post("/trusted", status_code=204)
    async def trust(body: Trust):
        """"Always trust this site/sender": appends to Oni — Trusted Sources.md. Dashboard click only, never a tool."""
        if body.kind not in ("site", "sender"):
            raise HTTPException(422, "kind must be site or sender")
        try:
            trusted.believed()  # a first look adopts what the note says already
            add_trusted(trusted.vault_dir, body.kind, body.value)
            trusted.approve_named_in(body.value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    # ---- the Stream -----------------------------------------------------------------------------

    @api.post("/stream", status_code=202)
    async def send(body: Send):
        if body.channel not in CHANNELS:
            raise HTTPException(422, f"channel must be one of {CHANNELS}")
        try:
            prompt = body.text + attachment_note(get_settings(), body.attachments) if body.attachments else None
            return await stream.submit(body.text, channel=body.channel, pinned=body.space or None, prompt=prompt)
        except KeyError:
            raise HTTPException(404, "unknown space") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/stream/warm")
    async def warm(space: str = NO_SPACE, draft: Draft | None = None):
        """He is about to write in this Space (the box got the focus, say), or is writing ``draft`` without having chosen one.
        The draft is only compared with the Spaces: not stored, not logged, not shown to a model. Safe to call often."""
        return {"warm": await stream.warm(space, draft.text if draft else "")}

    @api.get("/stream")
    async def page(before: int | None = None, limit: int = Query(50, ge=1, le=200), space: str | None = None,
                   q: str | None = None, since: float | None = None, after: int | None = None):
        rows = threads.stream(before=before, limit=limit, space=space, query=q or None, since=since, after=after)
        return {"messages": rows, "queued": stream.queued(), "running": stream.running(), "approvals": pending()}

    def pending() -> list[dict[str, Any]]:
        """Every pending approval. A Space turn's carries its message (the card shows inline under it after a reload);
        anything else (a background job) has ``space`` None and ``job`` set to what asked."""
        out = []
        for a in approvals.pending() if approvals else []:
            thread = threads.get(a.thread_id)
            base = {"id": a.id, "tool": a.tool, "input": a.input, "reason": a.reason, "taint_only": a.taint_only}
            if thread is not None and thread.kind == "space":
                sid = thread.project_id or NO_SPACE
                running = stream.running().get(sid)
                out.append({**base, "space": sid, "message_id": running["message_id"] if running else None, "job": None})
            else:
                out.append({**base, "space": None, "message_id": None, "job": thread.title if thread else a.thread_id})
        return out

    @api.get("/stream/turn/{turn_id}")
    async def turn_detail(turn_id: str):
        """Every tool call, thinking block and approval of one turn (scroll-back in panel C)."""
        if trace is None:
            raise HTTPException(404, "no trace store")
        detail = trace.conversation_turn(turn_id)
        if detail is None:
            raise HTTPException(404, "unknown turn")
        stage_history.attach_onstage([detail])  # an Onstage call expands to the journal entry it produced
        return detail

    @api.patch("/stream/{message_id}")
    async def correct(message_id: int, body: Correct):
        try:
            return stream.correct(message_id, body.space)
        except KeyError:
            raise HTTPException(404, "unknown message or space") from None
        except RuntimeError:
            raise HTTPException(409, "this message is running: stop it, then send it again") from None

    @api.delete("/stream/{message_id}", status_code=204)
    async def cancel(message_id: int):
        if not stream.cancel_queued(message_id):
            raise HTTPException(409, "only a queued message can be cancelled")
        threads.delete_message(message_id)

    @api.get("/stream/events")
    async def events():
        q = stream.watch()

        async def gen():
            try:
                yield {"event": "hello", "data": json.dumps({"data": {"type": "hello"}, "ts": time.time()})}
                while True:
                    try:
                        event = await asyncio.wait_for(q.get(), timeout=15)
                    except TimeoutError:
                        yield {"event": "ping", "data": "{}"}
                        continue
                    # The whole event rides in "data" (the dashboard's SSE parser keeps only data and ts).
                    yield {"event": event["type"], "data": json.dumps({"data": event, "ts": event["ts"]}, default=str)}
            finally:
                stream.unwatch(q)

        return EventSourceResponse(gen())

    return api

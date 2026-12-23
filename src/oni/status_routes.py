"""HTTP API for how Oni is doing: health, who answers, and the live graphs of the Vault and the agents."""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import asdict

from fastapi import APIRouter, HTTPException
from sse_starlette.sse import EventSourceResponse

from oni import stage_live
from oni.activity import live_view
from oni.engine.base import Engine
from oni.events import Event
from oni.lessons import Lessons
from oni.local_only import LOCAL
from oni.outage import OutageMonitor
from oni.threads import ThreadStore
from oni.turns import TurnManager
from oni.usage import UsageTracker
from oni.vault_graph import VaultGraph


def build_status_router(engine: Engine, usage: UsageTracker, outage: OutageMonitor, turns: TurnManager, threads: ThreadStore,
                        vault_graph: VaultGraph, agent_graph: dict, learned: Lessons) -> APIRouter:
    api = APIRouter()

    # ---- health / usage -------------------------------------------------------------
    @api.get("/health")
    async def health():
        snap = usage.snapshot
        five_hour, seven_day = snap.current()
        down = outage.state()
        return {
            "status": "degraded" if down else "ok",
            "outage": down,
            "engine": engine.name,
            "active_turns": turns.active(),
            "usage": {"five_hour": five_hour, "seven_day": seven_day, "seen_at": snap.seen_at or None,
                      "status": snap.status, "resets_at": snap.resets_at},
            "answering": "codex" if usage.codex_answers() else "claude",
            "claude_blocked": usage.claude_blocked(),  # login | rate_limit | None: why Claude would refuse a message now
            "codex": {"available": usage.stand_in, "ready": usage.codex.ready, "back_at": usage.codex.back_at,
                      "five_hour": usage.codex.five_hour, "weekly": usage.codex.weekly, "seen_at": usage.codex.seen_at or None},
            "defer_background": usage.should_defer_job(),  # automations and the brief wait
            "defer_housekeeping": usage.should_defer_background(),  # the memory pass and the Working Logs wait
        }

    # ---- what Oni has learned (loopback-only: it says how Mohit likes things done) ----------
    @api.get("/lessons", dependencies=LOCAL)
    async def lessons():
        return {"lessons": [asdict(rule) for rule in learned.active()]}

    @api.delete("/lessons/{lesson_id}", dependencies=LOCAL)
    async def forget_lesson(lesson_id: int):
        if not learned.forget(lesson_id):
            raise HTTPException(404, "no such lesson")
        return {"forgotten": lesson_id}

    # ---- live graphs (loopback-only: note names and what Oni is doing right now) ----------
    @api.get("/vault/graph", dependencies=LOCAL)
    async def vault_graph_endpoint():
        return vault_graph.get()

    @api.get("/agents/graph", dependencies=LOCAL)
    async def agents_graph_endpoint():
        return agent_graph

    @api.get("/live", dependencies=LOCAL)
    async def live():
        """Every thread's activity as small display-only events, for the Vault and agent graphs, and what Stage is doing."""
        q = turns.watch()
        space_of: dict[str, str | None] = {}

        def space_for(thread_id: str) -> str | None:
            if thread_id not in space_of:
                t = threads.get(thread_id)
                space_of[thread_id] = (t.project_id or "none") if t is not None and t.kind == "space" else None
            return space_of[thread_id]

        async def watch_stage():
            async for view in stage_live.glances():
                q.offer(("", Event("stage", view)), must=True)  # a lost view could leave "Working" on the page

        async def gen():
            stage = asyncio.create_task(watch_stage())
            try:
                while True:
                    thread_id, event = await q.get()
                    if event.type == "stage":  # not a thread's
                        yield {"event": "stage", "data": json.dumps({"type": "stage", "data": event.data, "ts": event.ts})}
                        continue
                    view = live_view(event.type, event.data)
                    if view is not None:
                        data = {**view, "thread_id": thread_id, "space": space_for(thread_id)}
                        yield {"event": event.type, "data": json.dumps({"type": event.type, "data": data, "ts": event.ts})}
            finally:
                turns.unwatch(q)
                stage.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stage

        return EventSourceResponse(gen())

    return api

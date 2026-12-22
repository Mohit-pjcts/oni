"""HTTP API for what Oni does by itself: automations, the daily brief and calendar alerts.

Changing any of it is loopback-only: an automation carries standing permissions, so it takes a human at the Mac, never a model
or the tailnet. Scheduled tasks are in ``dashboard_routes.py``.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from oni.alerts import AlertService
from oni.automations import AutomationError, AutomationRunner, AutomationStore
from oni.brief import BriefService
from oni.local_only import LOCAL
from oni.mentions import Mentions


class NewAutomation(BaseModel):
    name: str
    goal: str
    hour: int | None = None  # HKT; None = run only on demand
    pre_approved: list[dict] = []  # [{"tool": "send_imessage", "recipients": ["+852..."]}]


class AutomationPatch(BaseModel):
    enabled: bool


class BriefPatch(BaseModel):
    enabled: bool | None = None
    hour: int | None = None
    quiet_start: int | None = None
    quiet_end: int | None = None


class AlertsPatch(BaseModel):
    enabled: bool | None = None
    quiet_start: int | None = None
    quiet_end: int | None = None
    lead_minutes: int | None = None


def build_job_router(automations: AutomationStore, automation_runner: AutomationRunner, brief: BriefService,
                     alerts: AlertService, mentions: Mentions) -> APIRouter:
    api = APIRouter()

    @api.get("/instagram-mentions", dependencies=LOCAL)
    async def mention_state():
        return mentions.summary()

    @api.patch("/instagram-mentions", dependencies=LOCAL)
    async def mention_update(body: AutomationPatch):
        mentions.switch(body.enabled)
        return mentions.summary()

    # ---- automations: standing permissions, so loopback-only (a human at the Mac, never a model or the tailnet)
    @api.get("/automations", dependencies=LOCAL)
    async def list_automations():
        return [a.to_dict() for a in automations.list()]

    @api.post("/automations", status_code=201, dependencies=LOCAL)
    async def create_automation(body: NewAutomation):
        try:
            return automations.create(body.name, body.goal, body.hour, body.pre_approved).to_dict()
        except AutomationError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.patch("/automations/{aid}", dependencies=LOCAL)
    async def patch_automation(aid: str, body: AutomationPatch):
        if not automations.set_enabled(aid, body.enabled):
            raise HTTPException(404, "unknown automation")
        return automations.get(aid).to_dict()  # type: ignore[union-attr]

    @api.delete("/automations/{aid}", status_code=204, dependencies=LOCAL)
    async def delete_automation(aid: str):
        if not automations.delete(aid):
            raise HTTPException(404, "unknown automation")

    @api.get("/automations/{aid}/runs", dependencies=LOCAL)
    async def automation_runs(aid: str):
        if automations.get(aid) is None:
            raise HTTPException(404, "unknown automation")
        return automations.runs(aid)

    @api.post("/automations/{aid}/run", dependencies=LOCAL)
    async def run_automation(aid: str):
        a = automations.get(aid)
        if a is None:
            raise HTTPException(404, "unknown automation")
        r = await automation_runner.run(a, force=True)
        return {"status": r.status, "text": r.text, "error": r.error, "thread_id": r.thread_id, "tool_calls": r.tool_calls}

    # ---- proactive brief (opt-in) -----------------------------------------------------
    @api.get("/brief")
    async def brief_state():
        return {"settings": brief.settings(), "history": brief.history()}

    @api.patch("/brief", dependencies=LOCAL)
    async def brief_update(body: BriefPatch):
        try:
            return brief.update(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/brief/run-now", dependencies=LOCAL)
    async def brief_run_now():
        r = await brief.run(force=True)
        return {"status": r.status, "text": r.text, "error": r.error, "thread_id": r.thread_id}

    @api.delete("/brief/history", status_code=204, dependencies=LOCAL)
    async def brief_clear():
        brief.delete()

    @api.delete("/brief/history/{entry_id}", status_code=204, dependencies=LOCAL)
    async def brief_delete(entry_id: int):
        if not brief.delete(entry_id):
            raise HTTPException(404, "unknown entry")

    # ---- material-change alerts (opt-in, plain code, calendar only) ------------------------
    @api.get("/alerts")
    async def alerts_state():
        return {"settings": alerts.settings(), "history": alerts.history()}

    @api.patch("/alerts", dependencies=LOCAL)
    async def alerts_update(body: AlertsPatch):
        try:
            return alerts.update(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.post("/alerts/check-now", dependencies=LOCAL)
    async def alerts_check_now():
        return await alerts.check(force=True)

    @api.delete("/alerts/history", status_code=204, dependencies=LOCAL)
    async def alerts_clear():
        alerts.delete_history()

    return api

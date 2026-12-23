"""What Stage is hearing and doing right now, for the dashboard: the ``stage`` events of ``GET /live``, and ``POST /stage/stop``.

Stage has its own event stream, but it needs the launch token (which a web page must not hold) and carries every control
of every window. This passes on only what a person would want to glance at: the words being heard, which app is worked in,
the last few steps and the result. Loopback-only, because it is still about what is on the screen. It never starts Stage:
looking at a page must not switch on the program that drives the Mac. The views travel on the page's existing ``/live``
connection: a browser opens only six to one address, so a feed of their own would freeze Oni in a second tab.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException

from oni.local_only import require_local_client
from oni.tools.stage_tools import StageClient

STEPS_SHOWN = 4
TEXT_CHARS = 160
RETRY_SECONDS = 5.0
OFF: dict[str, Any] = {"phase": "off", "words": None, "run_id": None, "tasks": [], "steps": []}

router = APIRouter(prefix="/stage", dependencies=[Depends(require_local_client)])


def _short(value: Any) -> str | None:
    text = " ".join(str(value or "").split())
    return (text if len(text) <= TEXT_CHARS else text[: TEXT_CHARS - 1] + "…") or None


class Glance:
    """Stage's newest state and the steps of its newest run, as one small view."""

    def __init__(self) -> None:
        self._state: dict[str, Any] = {}
        self._steps: dict[str, list[str]] = {}

    def feed(self, event: str, data: dict[str, Any]) -> bool:
        """Take one event of Stage's stream. True when it may change what is shown."""
        if event == "state":
            self._state = data
            return True
        if event == "line" and data.get("type") == "step" and (step := _short(data.get("acted"))):
            run_id = str(data.get("runId") or "")
            self._steps = {run_id: [*self._steps.get(run_id, []), step][-STEPS_SHOWN:]}  # only the newest run matters
            return True
        return False

    def view(self) -> dict[str, Any]:
        runs = self._state.get("runs") or []
        run = runs[0] if runs and isinstance(runs[0], dict) else None
        words = _short(self._state.get("hearing"))
        if run is None:
            return {**OFF, "phase": "listening" if words else "idle", "words": words}
        running = run.get("status") == "running"
        if words and not running:  # a new request: what the last one did is no longer the news
            return {**OFF, "phase": "listening", "words": words}
        phase = "acting" if running else {"stopped": "stopped", "error": "failed"}.get(
            str(run.get("status")), "done" if run.get("outcome") == "done" else "failed")
        tasks = [{"app": t.get("app"), "status": t.get("status"), "goal": _short(t.get("goal")), "now": _short(t.get("now")),
                  "answer": _short(t.get("answer") or (t.get("exception") or {}).get("reason"))}
                 for t in run.get("tasks") or [] if isinstance(t, dict)]
        run_id = str(run.get("runId") or "")
        return {"phase": phase, "words": words, "run_id": run_id, "tasks": tasks, "steps": self._steps.get(run_id, [])}


async def _events(client: httpx.AsyncClient, base: str, token: str) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    async with client.stream("GET", base + "/events", headers={"X-Stage-Token": token}) as response:
        response.raise_for_status()
        event = ""
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                with contextlib.suppress(ValueError):
                    data = json.loads(line[6:])
                    if isinstance(data, dict):
                        yield event, data


async def glances(retry: float = RETRY_SECONDS) -> AsyncIterator[dict[str, Any]]:
    """Every change of the view, from now on. Stage not running is a view too, and it is looked for again."""
    last: dict[str, Any] | None = None
    while True:
        base, token = StageClient().connection()
        try:
            if httpx.URL(base).host not in {"127.0.0.1", "localhost", "::1"}:
                raise httpx.InvalidURL("Stage must run on loopback.")
            glance = Glance()
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, read=None), trust_env=False) as client:
                async for event, data in _events(client, base, token):
                    if glance.feed(event, data) and (view := glance.view()) != last:
                        last = view
                        yield view
        except (httpx.HTTPError, httpx.InvalidURL, OSError):
            pass
        if last != OFF:
            last = OFF
            yield OFF
        await asyncio.sleep(retry)


@router.post("/stop")
async def stop() -> dict[str, bool]:
    """Stop whatever Stage is doing on the Mac. Straight to a running Stage; one that is off has nothing to stop."""
    base, token = StageClient().connection()
    try:
        if httpx.URL(base).host not in {"127.0.0.1", "localhost", "::1"}:
            raise httpx.InvalidURL("Stage must run on loopback.")
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
            response = await client.post(base + "/api/stop", json={}, headers={"X-Stage-Token": token})
            response.raise_for_status()
            return {"stopped": bool(response.json().get("stopped"))}
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Stage did not answer, so nothing was stopped.") from exc

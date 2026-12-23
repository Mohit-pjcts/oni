"""RunPod: GPU pods and serverless jobs under a hard monthly cap (PLAN decisions 9, adopted rules).

Never asks per job (except on a tainted turn, see policy), but **fails closed on a $20/month cap**, unless Mohit has
switched that off in the Cost tab (:mod:`oni.caps`)
(``RUNPOD_MONTHLY_CAP_USD``) through :class:`oni.spend.Ledger`:

* Every paid action first *reserves* an estimate; a reservation that would pass the cap is refused.
* A pod always has a hard deadline (``max_hours``). The watchdog (:meth:`Watchdog.sweep`, run every
  minute by the tools server) terminates overdue pods and settles their real cost.
* After a pod is created the real hourly ``cost`` replaces the table estimate; if that pushes the month
  over the cap the pod is terminated immediately.
* No billable call is ever retried; one job = one ledger id.

LIMITS, stated plainly: RunPod's REST API exposes no GPU-utilisation signal, so "idle >15 minutes"
cannot be detected for pods; the deadline is the backstop (serverless flex workers scale to zero on
their own). Rate tables below are conservative planning numbers and are UNVERIFIED against live
prices; the pod's own ``cost`` and the post-run settle are the truth. This module has been
exercised only against a mocked HTTP API (no RunPod key existed when it was written).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer

from oni import caps
from oni.config import get_settings
from oni.db import connect
from oni.spend import CapExceeded, Ledger
from oni.tools.context import ToolContext

log = logging.getLogger(__name__)

# The host in RunPod's published OpenAPI file (rest.runpod.io) does not exist in DNS; the official SDK and the live
# API use api.runpod.io/v2 (verified 2026-12-14 with GET /v2/pods). Override with RUNPOD_API_BASE_URL.
REST = os.environ.get("RUNPOD_API_BASE_URL", "https://api.runpod.io").rstrip("/") + "/v2"
RUN = "https://api.runpod.ai/v2"
PROVIDER = "runpod"
MAX_PODS = 2
MAX_HOURS = 6.0
POD_PREFIX = "oni-"
SERVERLESS_USD_PER_SECOND = 0.0010  # UNVERIFIED planning rate (flex workers ~0.0003-0.002)
POLL_S = 3.0
RATE_PER_HOUR = {  # UNVERIFIED conservative planning rates, replaced by the pod's own hourly cost
    "NVIDIA GeForce RTX 4090": 0.80, "NVIDIA GeForce RTX 3090": 0.50, "NVIDIA GeForce RTX 5090": 1.30,
    "NVIDIA RTX A5000": 0.40, "NVIDIA A40": 0.60, "NVIDIA L40S": 1.10, "NVIDIA RTX 6000 Ada Generation": 1.20,
    "NVIDIA A100 80GB PCIe": 2.20, "NVIDIA A100-SXM4-80GB": 2.40, "NVIDIA H100 80GB HBM3": 3.50, "NVIDIA H200": 4.50,
}
DEFAULT_RATE = 4.0  # unknown GPU: assume expensive so the cap check stays safe

SCHEMA = """
CREATE TABLE IF NOT EXISTS pods (
    pod_id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL, name TEXT NOT NULL, gpu TEXT NOT NULL,
    cost_per_hr REAL NOT NULL, started_at REAL NOT NULL, deadline REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'running', ended_at REAL, final_usd REAL, note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS jobs (
    ledger_id TEXT PRIMARY KEY, endpoint_id TEXT NOT NULL, run_id TEXT NOT NULL,
    max_usd REAL NOT NULL, status TEXT NOT NULL DEFAULT 'running', created_at REAL NOT NULL
);
"""


class RunPodError(Exception):
    """A refusal or API failure, phrased for the model to read."""


def _key() -> str:
    key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not key:
        raise RunPodError("RUNPOD_API_KEY is not set in Oni's .env.")
    return key


class RunPodApi:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def _req(self, method: str, url: str, **kw: Any) -> Any:
        async with httpx.AsyncClient(transport=self._transport, timeout=60.0) as c:
            r = await c.request(method, url, headers={"Authorization": f"Bearer {_key()}"}, **kw)
        if r.status_code == 404 and method == "DELETE":
            return None  # already gone
        if r.status_code >= 400:
            raise RunPodError(f"RunPod {r.status_code}: {r.text[:200]}")
        return r.json() if r.content else None

    async def create_pod(self, body: dict) -> dict:
        return await self._req("POST", f"{REST}/pods", json=body)

    async def delete_pod(self, pod_id: str) -> None:
        await self._req("DELETE", f"{REST}/pods/{pod_id}")

    async def list_pods(self) -> list[dict]:
        data = await self._req("GET", f"{REST}/pods") or {}
        return data.get("pods", []) if isinstance(data, dict) else data

    async def submit(self, endpoint_id: str, payload: dict) -> dict:
        return await self._req("POST", f"{RUN}/{endpoint_id}/run", json={"input": payload})

    async def status(self, endpoint_id: str, run_id: str) -> dict:
        return await self._req("GET", f"{RUN}/{endpoint_id}/status/{run_id}")

    async def cancel(self, endpoint_id: str, run_id: str) -> dict:
        return await self._req("POST", f"{RUN}/{endpoint_id}/cancel/{run_id}")


class Watchdog:
    """Owns pod bookkeeping and the deadline sweep. All money movement goes through the ledger."""

    def __init__(self, api: RunPodApi, ledger: Ledger, cap_usd: float, db_path: Path,
                 clock: Callable[[], float] = time.time) -> None:
        self.api, self.ledger, self.cap, self.clock = api, ledger, cap_usd, clock
        self._db = connect(db_path)
        self._db.executescript(SCHEMA)

    # -- pods ---------------------------------------------------------------------
    def running(self) -> list[Any]:
        return self._db.execute("SELECT * FROM pods WHERE status='running' ORDER BY started_at").fetchall()

    def add_pod(self, pod_id: str, ledger_id: str, name: str, gpu: str, cost_per_hr: float, max_hours: float) -> None:
        now = self.clock()
        self._db.execute(
            "INSERT INTO pods(pod_id, ledger_id, name, gpu, cost_per_hr, started_at, deadline) VALUES (?,?,?,?,?,?,?)",
            (pod_id, ledger_id, name, gpu, cost_per_hr, now, now + max_hours * 3600),
        )

    async def terminate(self, pod_id: str, reason: str) -> float:
        """Delete the pod, settle its real cost (rate x elapsed, 1-minute minimum), return the USD."""
        row = self._db.execute("SELECT * FROM pods WHERE pod_id=?", (pod_id,)).fetchone()
        await self.api.delete_pod(pod_id)
        if row is None or row["status"] != "running":
            return 0.0
        elapsed_h = max(self.clock() - row["started_at"], 60.0) / 3600
        usd = round(elapsed_h * row["cost_per_hr"], 4)
        self.ledger.settle(row["ledger_id"], usd)
        self._db.execute("UPDATE pods SET status='terminated', ended_at=?, final_usd=?, note=? WHERE pod_id=?",
                         (self.clock(), usd, reason, pod_id))
        return usd

    async def sweep(self) -> list[str]:
        """Terminate every pod past its deadline. A failed delete is logged and retried next sweep."""
        done = []
        for row in self.running():
            if self.clock() >= row["deadline"]:
                try:
                    await self.terminate(row["pod_id"], "watchdog: deadline reached")
                    done.append(row["pod_id"])
                except RunPodError as exc:
                    log.error("watchdog could not terminate %s: %s", row["pod_id"], exc)
        return done

    async def run_forever(self, interval_s: float = 60.0) -> None:
        while True:
            try:
                await self.sweep()
            except Exception:
                log.exception("watchdog sweep failed")
            await asyncio.sleep(interval_s)

    # -- serverless jobs ----------------------------------------------------------
    def add_job(self, ledger_id: str, endpoint_id: str, run_id: str, max_usd: float) -> None:
        self._db.execute("INSERT INTO jobs(ledger_id, endpoint_id, run_id, max_usd, created_at) VALUES (?,?,?,?,?)",
                         (ledger_id, endpoint_id, run_id, max_usd, self.clock()))

    def job(self, endpoint_id: str, run_id: str) -> Any:
        return self._db.execute("SELECT * FROM jobs WHERE endpoint_id=? AND run_id=?", (endpoint_id, run_id)).fetchone()

    def finish_job(self, row: Any, status: str, execution_ms: float | None) -> float:
        usd = min(row["max_usd"], (execution_ms or 0) / 1000 * SERVERLESS_USD_PER_SECOND)
        self.ledger.settle(row["ledger_id"], usd)
        self._db.execute("UPDATE jobs SET status=? WHERE ledger_id=?", (status, row["ledger_id"]))
        return usd


def extract_media(output: Any) -> list[tuple[str, bytes]]:
    """Find base64 files in a worker's output (ComfyUI-style ``{"images":[{"filename","type":"base64","data"}]}``)."""
    found: list[tuple[str, bytes]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("data"), str) and (node.get("type") == "base64" or "filename" in node):
                try:
                    found.append((str(node.get("filename") or f"output-{len(found) + 1}.png"), base64.b64decode(node["data"], validate=True)))
                    return
                except ValueError:
                    pass
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(output)
    return found


def _kind(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return {".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".mp4": "video", ".webm": "video",
            ".mp3": "audio", ".wav": "audio", ".safetensors": "model"}.get(ext, "other")


def register(server: MCPServer, ctx: ToolContext) -> None:
    api: RunPodApi = ctx.extras.get("runpod") or RunPodApi(ctx.extras.get("http_transport"))
    clock: Callable[[], float] = ctx.extras.get("clock", time.time)
    limit = ctx.settings.runpod_monthly_cap_usd

    def monthly_cap() -> float:
        """What may be spent this month. Read for every paid call: Mohit can switch the cap off, and on again."""
        return limit if caps.on(ctx.settings.data_dir, "runpod") else math.inf

    dog: Watchdog = ctx.extras.get("watchdog") or Watchdog(api, ctx.ledger, limit, get_settings().db_path("runpod.sqlite"), clock)
    ctx.extras["watchdog"] = dog
    sleep = ctx.extras.get("sleep", asyncio.sleep)

    @server.tool()
    async def runpod_status() -> str:
        """RunPod spend this month against the hard cap, plus every running pod with its hourly rate
        and the time left before the watchdog terminates it."""
        spent = ctx.ledger.month_total(PROVIDER)
        cap = monthly_cap()
        lines = [f"RunPod this month: ${spent:.2f}, and Mohit has switched the monthly cap off." if math.isinf(cap)
                 else f"RunPod this month: ${spent:.2f} of ${cap:.2f} cap (${max(0.0, cap - spent):.2f} left)."]
        for p in dog.running():
            left = max(0, int((p["deadline"] - clock()) / 60))
            lines.append(f"- pod {p['pod_id']} '{p['name']}' {p['gpu']} ${p['cost_per_hr']:.2f}/h, {left} min until auto-terminate")
        if len(lines) == 1:
            lines.append("No pods running.")
        return "\n".join(lines)

    @server.tool()
    async def runpod_create_pod(image: str, gpu: str = "NVIDIA GeForce RTX 4090", max_hours: float = 1.0,
                                name: str = "job", container_disk_gb: int = 40, ports: list[str] | None = None,
                                env: dict[str, str] | None = None, with_hf_token: bool = False) -> str:
        """Start a GPU pod (for training/LoRA fine-tunes or heavy compute). BILLED BY THE HOUR. It is
        terminated automatically after `max_hours` (0.1-6), and creation is refused if it could push this
        month past the hard cap. At most 2 pods at a time. Always terminate with runpod_terminate_pod
        when the work is done; check cost with runpod_status. `with_hf_token=true` puts Mohit's read-only
        Hugging Face token into the pod as HF_TOKEN (for gated models); leave it false unless the image needs it
        and you trust the image: the pod's code can read it."""
        if not 0.1 <= max_hours <= MAX_HOURS:
            return f"Error: max_hours must be between 0.1 and {MAX_HOURS}."
        if len(dog.running()) >= MAX_PODS:
            return f"Error: {MAX_PODS} pods are already running; terminate one first."
        pod_env = dict(env or {})
        if with_hf_token:
            token = os.environ.get("HF_TOKEN", "").strip()
            if not token:
                return "Error: HF_TOKEN is not set in Oni's .env."
            pod_env["HF_TOKEN"] = token
        est_rate = RATE_PER_HOUR.get(gpu, DEFAULT_RATE)
        ledger_id = f"pod-{uuid.uuid4().hex[:10]}"
        try:
            ctx.ledger.reserve(PROVIDER, ledger_id, est_rate * max_hours, monthly_cap(), note=f"pod {gpu} x{max_hours}h")
        except CapExceeded as exc:
            return f"Error: refused, {exc}."
        body: dict[str, Any] = {"name": f"{POD_PREFIX}{name}"[:60], "image": image, "gpu": {"id": gpu, "count": 1},
                                "disk": container_disk_gb, "ports": ports or [], "env": pod_env, "startSsh": True}
        try:
            pod = await api.create_pod(body)  # one attempt: a retry of a billable call is a second charge
        except RunPodError as exc:
            ctx.ledger.release(ledger_id)
            return f"Error: {exc}"
        pod_id = pod["id"]
        rate = float(pod.get("cost") or pod.get("costPerHr") or est_rate)  # live API reports $/h as "cost"
        ctx.ledger.settle(ledger_id, rate * max_hours)  # the real rate replaces the table estimate
        dog.add_pod(pod_id, ledger_id, body["name"], gpu, rate, max_hours)
        if ctx.ledger.month_total(PROVIDER) > (cap := monthly_cap()):
            await dog.terminate(pod_id, "real hourly rate would exceed the monthly cap")
            return (f"Error: the pod's real rate (${rate:.2f}/h x {max_hours}h) would exceed the ${cap:.2f} monthly cap, "
                    "so it was terminated immediately.")
        return (f"Pod {pod_id} started on {gpu} at ${rate:.2f}/h; auto-terminates in {max_hours} h "
                f"(reserved ${rate * max_hours:.2f}). Connect via its ports from the RunPod console details.")

    @server.tool()
    async def runpod_terminate_pod(pod_id: str) -> str:
        """Terminate a pod now and record what it actually cost (billing stops)."""
        try:
            usd = await dog.terminate(pod_id, "terminated by Oni")
        except RunPodError as exc:
            return f"Error: could not terminate {pod_id}: {exc}. The watchdog will retry at its deadline."
        return f"Pod {pod_id} terminated. Cost recorded: ${usd:.2f}. " + (await runpod_status())

    @server.tool()
    async def runpod_run_job(endpoint_id: str, input: dict, max_cost_usd: float = 1.0,
                             wait_seconds: int = 300, name: str = "") -> str:
        """Run a job on a RunPod Serverless endpoint (e.g. a ComfyUI/Flux/Wan image or video worker) and
        wait up to `wait_seconds` (max 600). Cost is capped per job by `max_cost_usd` and by the monthly
        hard cap. Image/video/audio files in the result are saved to the Media Library. If it is still
        running at the deadline you get the run id; check it with runpod_job_status."""
        if not 0 < max_cost_usd <= 10:
            return "Error: max_cost_usd must be between 0 and 10."
        ledger_id = f"job-{uuid.uuid4().hex[:10]}"
        try:
            ctx.ledger.reserve(PROVIDER, ledger_id, max_cost_usd, monthly_cap(), note=f"serverless {endpoint_id}")
        except CapExceeded as exc:
            return f"Error: refused, {exc}."
        try:
            run = await api.submit(endpoint_id, input)
        except RunPodError as exc:
            ctx.ledger.release(ledger_id)
            return f"Error: {exc}"
        run_id = run["id"]
        dog.add_job(ledger_id, endpoint_id, run_id, max_cost_usd)
        deadline = clock() + min(max(wait_seconds, 0), 600)
        while True:
            st = await api.status(endpoint_id, run_id)
            if st.get("status") in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
                return await _conclude(endpoint_id, run_id, st, name)
            if clock() >= deadline:
                return (f"Job {run_id} is still {st.get('status', 'running')} after {wait_seconds}s "
                        f"(up to ${max_cost_usd:.2f} reserved). Check with runpod_job_status('{endpoint_id}', '{run_id}').")
            await sleep(POLL_S)

    async def _conclude(endpoint_id: str, run_id: str, st: dict, name: str) -> str:
        row = dog.job(endpoint_id, run_id)
        usd = dog.finish_job(row, st["status"].lower(), st.get("executionTime")) if row and row["status"] == "running" else 0.0
        if st["status"] != "COMPLETED":
            return f"Job {run_id} {st['status']}: {st.get('error') or 'no detail'}. Cost recorded: ${usd:.2f}."
        output = st.get("output")
        saved = [ctx.media.save_bytes(_kind(fn), name or fn, Path(fn).suffix or ".bin", data, engine="runpod",
                                      endpoint_id=endpoint_id, run_id=run_id, cost_usd=usd)
                 for fn, data in extract_media(output)]
        text = json.dumps(output, default=str) if not saved else "(files saved)"
        files = "\n".join(str(s.path) for s in saved)
        return f"Job {run_id} completed. Cost recorded: ${usd:.2f}.\n" + (f"Saved to the Media Library:\n{files}" if saved else text[:4000])

    @server.tool()
    async def runpod_job_status(endpoint_id: str, run_id: str) -> str:
        """Check (and finish) a serverless job that was still running earlier."""
        try:
            st = await api.status(endpoint_id, run_id)
        except RunPodError as exc:
            return f"Error: {exc}"
        if st.get("status") in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
            return await _conclude(endpoint_id, run_id, st, "")
        return f"Job {run_id} is {st.get('status')}."

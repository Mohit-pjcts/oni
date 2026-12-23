"""Run Oni's real backend on INVENTED data and a scripted engine: for designing, testing and photographing the dashboard.

Everything the dashboard reads is seeded (Spaces, a linked Vault, days of Stream history with traces, board, calendar,
journal, automations, brief, alerts, media, costs) and every turn is a script, so it needs no Claude, no network, no
paid provider and shows nothing personal. The same ``--now`` always gives the same content.

    .venv/bin/python scripts/demo_stack.py                          # http://127.0.0.1:8890, dashboard/dist
    .venv/bin/python scripts/demo_stack.py --scenario busy          # three turns running, two queued
    .venv/bin/python scripts/demo_stack.py --dashboard some/dist --port 8891 --speed 4

Scenarios: ``normal``; ``empty`` (first run); ``busy``; ``approval`` (a send, a taint-only gate and a background job wait
for a click); ``error`` (Claude signed out, no Codex, providers unreadable); ``offline`` (the page loads, the API answers
503). And three where Claude is out and the real failover engine decides: ``codex`` (login expired, Codex answers), ``limit``
(usage limit reached, Codex answers) and ``neither`` (Codex is at its own limit too). ``stage``: Stage listens, works and answers, over and over.

In any scenario, what you type picks the turn: "email ..." asks for approval, "look up ..." reads the web and taints,
"code" or "table" shows rich Markdown, "fail" ends in an error, "long" runs for minutes, anything else searches the Vault.
"use up the limit" and "sign Claude out" make Claude stop half way, so Codex takes over; "bring Claude back" ends that.
A message of eight words or more about a "choir" gets the offer to make a Space.

``seal_process`` is the safety net: once called, this process cannot start a program, connect beyond loopback, or open
Mohit's real ~/.oni, Vault or Media. So a button that would send a message or call a provider fails instead.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import pwd
import random
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import unquote

from demo.fakes import DemoEngine, DemoNotifier, claude_usage, demo_limits, quick
from demo.seed import grow_vault, seed
from demo.turns import SIGNED_OUT
from demo.world import DAY, HKT, HOUR

SCENARIOS = ("normal", "empty", "busy", "approval", "error", "offline", "codex", "limit", "neither", "stage")

BLANK = ("ONI_NOTIFY_HANDLE", "ELEVENLABS_API_KEY", "ELEVENLABS_AGENT_ID", "RUNPOD_API_KEY", "HF_TOKEN", "GMAIL_MCP_SERVER_PATH",
         "GOOGLE_CALENDAR_MCP_SERVER_PATH", "GOOGLE_CALENDAR_MCP_CREDENTIALS", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY",
         "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def configure(root: Path, port: int, dashboard: Path | None = None) -> None:
    """Point every path Oni knows at ``root`` and blank every key. Call before importing ``oni``."""
    docs = root / "Documents"
    os.environ.update({"HOME": str(root), "CODEX_HOME": str(root / ".codex"), "ONI_DATA_DIR": str(root / ".oni"),
                       "ONI_VAULT_DIR": str(docs / "OniVault"), "ONI_MEDIA_DIR": str(docs / "OniMedia"),
                       "STAGE_RUNS_DIR": str(root / "stage-runs"), "STAGE_URL": "http://127.0.0.1:9", "ONI_SERVER_HOST": "127.0.0.1", "ONI_SERVER_PORT": str(port),
                       "ONI_TOOLS_PORT": str(port + 1), "ONI_FAILOVER": "off", **dict.fromkeys(BLANK, "")})
    if dashboard:
        os.environ["ONI_DASHBOARD_DIR"] = str(dashboard.resolve())


def seal_process() -> None:
    """Refuse, for the rest of this process, anything that could act on or read from the real world (an audit hook)."""
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)  # the real one, whatever $HOME says
    private = tuple(os.path.realpath(home / p).casefold() for p in (".oni", ".codex", "Documents/OniVault", "Documents/OniMedia"))

    def hook(event: str, args: tuple) -> None:
        if event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"):
            raise PermissionError(f"demo stack: starting a program is blocked ({args[0]!r})")
        if event == "socket.connect":
            address = args[1]
            if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
                raise PermissionError(f"demo stack: network is blocked ({address[0]})")
        if event in ("open", "sqlite3.connect", "os.listdir", "os.scandir") and args and isinstance(args[0], (str, bytes, os.PathLike)):
            name = os.fsdecode(args[0])
            if name.startswith("file:"):  # an SQLite URI
                name = re.sub("^//(localhost)?(?=/)", "", unquote(name[5:].split("?")[0]))
            path = os.path.realpath(os.path.expanduser(name)).casefold()  # the disk ignores case, and links lead anywhere
            if any(path == p or path.startswith(p + os.sep) for p in private):
                raise PermissionError(f"demo stack: {path} is private and blocked")

    sys.addaudithook(hook)


def build_demo(scenario: str = "normal", speed: float = 1.0, now: float | None = None, notes: int = 0) -> Any:
    """Seed the configured (temporary) folders and return Oni's real app wired to the fakes."""
    from oni import server
    from oni.approvals import ApprovalBroker
    from oni.config import get_settings
    from oni.engine.failover import FailoverEngine
    from oni.threads import ThreadStore
    from oni.trace_store import TraceStore
    from oni.usage import UsageTracker

    if scenario not in SCENARIOS:
        raise ValueError(f"scenario must be one of {', '.join(SCENARIOS)}")
    settings, now = get_settings(), now or time.time()
    threads, trace, usage, approvals = ThreadStore(), TraceStore(), UsageTracker(), ApprovalBroker(timeout_s=DAY)
    seed(settings, threads, trace, now, scenario)
    if notes:
        grow_vault(settings.vault_dir, notes, random.Random(2000))
    if scenario != "empty":
        five, seven = {"busy": (0.78, 0.61), "error": (0.02, 0.44), "limit": (1.0, 0.71)}.get(scenario, (0.34, 0.52))
        status = {"busy": "allowed_warning", "limit": "rejected"}.get(scenario, "allowed")
        usage.update(claude_usage(five, seven, status, max(now, time.time())))  # a window that has reset shows nothing
    engine: Any = DemoEngine(threads, approvals, usage, settings, speed, signed_out=scenario == "error")
    if scenario != "error":  # Oni's own failover, between two scripted engines
        engine = FailoverEngine(engine, DemoEngine(threads, approvals, usage, settings, speed, name="codex"), usage)
    if scenario == "neither":
        usage.codex.update({"primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": int(time.time() + 1.5 * HOUR)}})
    with mock.patch("oni.dashboard_routes.Limits", demo_limits(scenario)):
        app = server.create_app(engine=engine, threads=threads, approvals=approvals, usage=usage, settings=settings, schedule_jobs=False, trace=trace, notifier=DemoNotifier())
    if scenario in ("error", "codex", "neither"):
        usage.outage.failed("login", SIGNED_OUT.steps[0].data["message"])
    if scenario == "stage":
        from oni import stage_live

        stage_live.glances = lambda: stage_scene(speed)  # type: ignore[assignment]
    app.state.demo = scenario
    return app


async def stage_scene(speed: float) -> Any:
    """Someone speaks, Stage starts before they have finished, and answers."""
    said, steps = ["Open", "the", "tide", "tables", "and", "find", "high", "water", "at", "the", "pier", "on", "Saturday"], ['open "Tide tables"', 'type "pier"', 'click "Saturday"']
    idle: dict[str, Any] = {"phase": "idle", "words": None, "run_id": None, "tasks": [], "steps": []}
    task = {"app": "Safari", "status": "running", "goal": " ".join(said), "now": "reading the page", "answer": None}
    while True:
        yield idle
        await asyncio.sleep(1.5 / speed)
        for n in range(1, len(said) + 1):
            acting = {"phase": "acting", "run_id": "run-demo-0001", "tasks": [task], "steps": steps[:n // 6]} if n > 4 else {"phase": "listening"}
            yield {**idle, **acting, "words": " ".join(said[:n])}
            await asyncio.sleep(0.35 / speed)
        yield {**idle, "phase": "acting", "run_id": "run-demo-0001", "tasks": [task], "steps": steps}
        await asyncio.sleep(4 / speed)
        yield {**idle, "phase": "done", "run_id": "run-demo-0001", "steps": steps,
               "tasks": [{**task, "status": "done", "now": None, "answer": "High water at the pier on Saturday is at 14:20."}]}
        await asyncio.sleep(9 / speed)


async def open_scene(app: Any, scenario: str) -> None:
    """Start the live turns a scenario opens with (the app must be running)."""
    from oni.engine.base import TurnRequest

    stream, threads, turns = app.state.stream, app.state.threads, app.state.turns
    if scenario == "busy":
        for space, text, scene in (("OCEN2104", "Check the whole report against my notes", "report"), ("Kelpie", "Summarise everything we know about Kelpie", "drift"),
                                   ("Night Radio", "Master episode 4 and mark the chapters", "mix"), ("Kelpie", "Then turn it into a one-page handout", "drift"),
                                   ("OCEN2104", "And list what Kofi still has to check", "report")):
            await stream.submit(text, pinned=space, prompt=f"demo:{scene}")
    elif scenario == "approval":
        await stream.submit("Email Ines yes to the Alfama flat", pinned="Lisbon Trip", prompt="demo:send")
        await stream.submit("Email the pier to release the booking", pinned="Kelpie", prompt="demo:tainted")
        job = threads.create("Automation: Sunday training summary", kind="automation")
        turns.start(TurnRequest(job.id, "demo:job-send", background=True))


class Offline:
    """Serves the dashboard's files and answers every API call with 503: the page is open, the backend is gone."""

    def __init__(self, app: Any, dashboard: Path) -> None:
        self.app, self.dashboard = app, dashboard

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        path = scope.get("path", "/").lstrip("/") or "index.html"
        if scope["type"] == "http" and not (self.dashboard / path).is_file():
            await send({"type": "http.response.start", "status": 503, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"detail": "demo: the backend is offline"}'})
            return
        await self.app(scope, receive, send)


async def serve(scenario: str, port: int, speed: float, now: float | None, notes: int = 0) -> None:
    import uvicorn

    from oni.config import get_settings

    app = build_demo(scenario, speed, now, notes)
    dashboard = get_settings().dashboard_dir
    outer = Offline(app, dashboard) if scenario == "offline" else app
    api = uvicorn.Server(uvicorn.Config(outer, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=1))
    serving = asyncio.create_task(api.serve())
    while not api.started and not serving.done():
        await asyncio.sleep(0.02)
    if api.started:
        await open_scene(app, scenario)
        page = "" if (dashboard / "index.html").exists() else "  (no built dashboard found: npm run build:served, or --dashboard)"
        print(f"demo stack up: http://127.0.0.1:{port}  scenario {scenario}  state {get_settings().data_dir.parent}{page}", flush=True)
    await serving


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8890)
    p.add_argument("--speed", type=float, default=1.0, help="how fast live turns play (4 = four times faster)")
    p.add_argument("--scenario", choices=SCENARIOS, default="normal")
    p.add_argument("--dashboard", type=Path, help="a built dashboard to serve (default: $ONI_DASHBOARD_DIR, then dashboard/dist)")
    p.add_argument("--now", type=datetime.fromisoformat, help="seed as if it were this Hong Kong time, e.g. 2026-11-17T15:20 (default: now)")
    p.add_argument("--notes", type=int, default=0, help="pad the Vault to this many invented notes, e.g. 2000, to try the map at scale")
    a = p.parse_args()
    if a.port in (8765, 8770) or a.port + 1 in (8765, 8770):
        raise SystemExit("8765 and 8770 belong to the real Oni; pick another port")
    root = Path(tempfile.mkdtemp(prefix="oni-demo-")).resolve()
    try:
        configure(root, a.port, a.dashboard)
        with mock.patch("dotenv.dotenv_values", lambda *_, **__: {}):  # the real .env never reaches this process
            import oni.config
        import oni.quick
        import oni.tools.mac_tools

        oni.quick.query = quick
        oni.tools.mac_tools.calendar_list_events = lambda *_, **__: "No events."  # "Check now" would ask the Calendar app
        seal_process()
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(serve(a.scenario, a.port, a.speed, a.now.replace(tzinfo=HKT).timestamp() if a.now else None, a.notes))
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()

"""Oni backend: the HTTP/SSE API the dashboard, iPhone app and CLI talk to (PLAN decision 4).

Session-centric: Threads own the transcript; a Turn runs detached on a Thread and streams
:class:`~oni.events.Event` objects over SSE; approvals are first-class resources.

This file is the wiring: ``create_app`` makes every store and service, starts and stops the background jobs, and includes the
routes, which are in the ``*_routes.py`` file of their subject.
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import importlib.util
import logging
import os
import signal
import socket
import sys
from contextlib import asynccontextmanager
from typing import IO

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from oni import lessons, quick, skills, stage_history, stage_live
from oni.agent_graph import build_agent_graph
from oni.alerts import AlertService
from oni.approvals import ApprovalBroker
from oni.automations import AutomationRunner, AutomationStore
from oni.board import Board
from oni.board_routes import build_board_router
from oni.brief import BriefService
from oni.channel_routes import build_channel_router
from oni.config import Settings, get_settings
from oni.dashboard_routes import build_dashboard_router
from oni.engine.base import Engine
from oni.engine.claude import ClaudeEngine
from oni.engine.codex import CodexEngine
from oni.engine.failover import FailoverEngine
from oni.events import Event
from oni.family import Family
from oni.job_routes import build_job_router
from oni.lessons import Lessons
from oni.local_only import OTHER_ORIGINS, require_mohits_click
from oni.media import MediaLibrary
from oni.media_routes import build_media_router
from oni.notify import Notifier
from oni.outage import OutageMonitor
from oni.phone import PhoneStore
from oni.retention import Retention
from oni.router import SpaceRouter
from oni.scheduled_tasks import TaskRunner, TaskStore
from oni.scheduler import ticker
from oni.skill_pass import SkillPass
from oni.skills import Skills
from oni.spaces import SpaceRegistry
from oni.stage_mind import StageMind, build_mind_router
from oni.status_routes import build_status_router
from oni.stream import SpaceStream
from oni.stream_routes import build_stream_router
from oni.thread_routes import build_thread_router
from oni.threads import ThreadStore
from oni.token_log import TokenLog
from oni.trace_store import TraceStore
from oni.tracing import setup as setup_tracing
from oni.trusted import ASKS_AS, TrustedLedger, TrustedWatch
from oni.turns import TurnManager
from oni.usage import UsageTracker
from oni.vault import Vault, keeper
from oni.vault.embed import MODEL_NAME, Embedder, NullEmbedder, SentenceEmbedder
from oni.vault_cards import CardWriter
from oni.vault_graph import VaultGraph
from oni.writeback_sweep import WritebackSweep

log = logging.getLogger(__name__)


def own_data_dir(settings: Settings) -> IO[str] | None:
    """Claim the data folder for this process (released when the file closes, or the process dies). None if another
    server has it: that one's running turns must not be taken for leftovers of a crash, and its background jobs must
    not run twice. Starting ``oni-server`` a second time gets this far before it finds the port taken."""
    lock = settings.db_path("server.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def port_taken(host: str, port: int) -> bool:
    """Is something listening there already? Any other problem with the address is uvicorn's to report."""
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # like uvicorn: a socket in TIME_WAIT is not in the way
        try:
            s.bind((host, port))
        except OSError as exc:
            return exc.errno == errno.EADDRINUSE
    return False


class DashboardFiles(StaticFiles):
    """The built dashboard. A file under ``assets/`` carries its content's hash in its name, so a browser may keep it for
    good; every other one (the page that names them) is checked each time, so a new build shows at the next reload."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        found = response.status_code in (200, 304) and path.startswith("assets/")
        response.headers["cache-control"] = "public, max-age=31536000, immutable" if found else "no-cache"
        return response


def create_app(
    engine: Engine | None = None,
    threads: ThreadStore | None = None,
    approvals: ApprovalBroker | None = None,
    usage: UsageTracker | None = None,
    settings: Settings | None = None,
    schedule_jobs: bool = True,
    trace: TraceStore | None = None,
    router_embedder: Embedder | None = None,
    notifier: Notifier | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    if router_embedder is None:
        # bge-small without the retrieval prefix: the router compares messages with short profiles and examples.
        has_st = importlib.util.find_spec("sentence_transformers") is not None
        router_embedder = SentenceEmbedder(MODEL_NAME, max_seq_length=256) if has_st and schedule_jobs else NullEmbedder()
    threads = threads or ThreadStore()
    approvals = approvals or ApprovalBroker()
    usage = usage or UsageTracker(settings.data_dir / "usage.json")
    notifier = notifier or Notifier(settings)
    outage = usage.outage = OutageMonitor(notifier, quick.probe, stand_in=usage.codex_answers)
    if engine is None:
        engine = ClaudeEngine(threads, approvals, usage, settings)
        if os.environ.get("ONI_FAILOVER", "on") != "off" and CodexEngine.available():
            engine = FailoverEngine(engine, CodexEngine(threads, approvals, usage, settings), usage)
    trace = TraceStore() if trace is None else trace
    tokens = quick.tokens = TokenLog(settings.db_path("tokens.sqlite"))
    turns = TurnManager(engine, trace, tokens)
    mind = StageMind(settings, usage, tokens)
    spaces = SpaceRegistry(settings.vault_dir)
    media = MediaLibrary(settings.media_dir, extra_roots=lambda: [(s.id, s.media_dir) for s in spaces.list()])
    board = Board()
    learned = Lessons(settings.db_path(lessons.FILE))
    skill_book = Skills(settings.db_path(skills.FILE), settings.vault_dir)
    skill_pass = SkillPass(threads, turns, usage, trace, skill_book)
    sweep = WritebackSweep(threads, turns, usage, trace, lessons=learned)
    automations = AutomationStore()
    automation_runner = AutomationRunner(automations, threads, turns, usage, notifier)
    brief = BriefService(threads, turns, usage, notifier)
    alerts = AlertService(notifier)
    phone = PhoneStore()
    vault = Vault(settings.vault_dir, embedder=NullEmbedder())  # write-back only; search lives in oni-tools
    vault_graph = VaultGraph(vault)
    cards = CardWriter(vault, threads, turns, usage)

    async def keep_vault() -> None:
        await asyncio.to_thread(keeper.keep, settings.vault_dir, vault.log_change)

    async def learn_from_mistakes() -> None:
        await asyncio.to_thread(learned.from_mistakes, trace)

    async def look_at_skills() -> None:
        await asyncio.to_thread(skill_book.sync)

    agent_graph = build_agent_graph()
    space_router = SpaceRouter(spaces, threads, settings.db_path("router.sqlite"), embedder=router_embedder,
                               model_down=lambda: outage.state() is not None)
    stream = SpaceStream(threads, turns, spaces, usage, settings, router=space_router.route,
                         vault_log=vault.log_change, learn=space_router.learn, suggest=space_router.suggest,
                         notifier=notifier, guess=space_router.guess)

    task_runner = TaskRunner(TaskStore(), stream, notifier, outage, stand_in=usage.codex_answers)
    trusted = TrustedLedger(settings.vault_dir, settings.data_dir)

    async def show_question(event: Event) -> None:
        kind = "job_approval" if event.type == "approval_request" else "job_resolved"
        stream.publish(kind, None, {**event.data, "job": ASKS_AS, "thread_id": ASKS_AS})

    trusted_watch = TrustedWatch(trusted, approvals, show_question)
    retention = Retention(threads, trace, turns.active, settings.job_retention_days)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stream.start()
        jobs: list[asyncio.Task] = []

        async def take_over() -> None:
            """Report what the previous run left unfinished, then start the background jobs. In that order: the first tick
            may start a task, which must not look like a leftover."""
            try:
                await stream.recover()  # first: the tasks look at how their messages ended
            except Exception:  # an Oni that starts is worth more than the report
                log.exception("restart recovery of the Stream failed")
            for job in (task_runner, automation_runner):
                try:
                    job.recover()
                except Exception:
                    log.exception("restart recovery failed (%s)", type(job).__name__)
            app.state.foreign_data = False
            if schedule_jobs:
                jobs.extend(asyncio.create_task(ticker(name, job, every)) for name, job, every in (
                    ("outage", outage.tick, 30.0),
                    ("restart notice", stream.deliver, 30.0),
                    ("working log", stream.log_idle_sessions, 600.0),
                    ("memory pass", sweep.run_pending, 60.0),
                    ("lessons", learn_from_mistakes, 86_400.0),
                    ("skill notes", look_at_skills, 600.0),
                    ("skill pass", skill_pass.run_pending, 120.0),
                    ("automations", automation_runner.run_due, 60.0),
                    ("scheduled tasks", task_runner.run_due, 30.0),
                    ("brief", brief.run_if_due, 60.0),
                    ("alerts", alerts.check, 300.0),
                    ("retention", retention.run, 86_400.0),
                    ("vault keeper", keep_vault, 3600.0),
                    ("vault summaries", cards.run, 6 * 3600.0),
                    ("trusted sources", trusted_watch.check, 20.0),
                ))

        lock = own_data_dir(settings)

        async def wait_for_owner() -> None:
            nonlocal lock
            while lock is None:
                await asyncio.sleep(5)
                lock = own_data_dir(settings)
            log.warning("the other Oni server is gone: taking over its background jobs")
            await take_over()

        if lock:
            await take_over()  # before any request is accepted
        else:
            log.warning("another Oni server is using %s: this one only reads until it stops", settings.data_dir)
            app.state.foreign_data = True
            jobs.append(asyncio.create_task(wait_for_owner()))
        if hasattr(router_embedder, "load"):
            # Load the router's embedding model off the event loop; until then it routes by alias only.
            loading = asyncio.create_task(asyncio.to_thread(router_embedder.load))

            def report(done: asyncio.Task) -> None:
                if not done.cancelled() and (exc := done.exception()):
                    log.warning("router embedder failed: %s", exc)

            loading.add_done_callback(report)
        yield
        # Nothing is marked finished on the way down: whatever is still open is reported by the next start's recovery.
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await trusted_watch.close()
        await task_runner.close()
        await stream.close()
        await turns.shutdown()
        await mind.close()
        if lock:
            lock.close()

    async def owner_only(request: Request) -> None:
        """While another server owns the data folder, take no work: at that server's next start its recovery could not tell
        this one's live messages from leftovers, and would report them as cut off or run them a second time."""
        if app.state.foreign_data and request.method not in ("GET", "HEAD", "OPTIONS"):
            raise HTTPException(503, "another Oni server is using this data folder; this one takes no work until it stops")

    app = FastAPI(title="Oni", version="0.1.0", lifespan=lifespan, dependencies=[Depends(require_mohits_click), Depends(owner_only)])
    app.state.foreign_data = False
    # The dashboard in development (Vite) and in the Tauri app is a different origin from the API. Only those two are allowed; the
    # backend has no credentials to protect via CORS, but a random website must not be able to script the local API from the
    # user's browser (requests that need no CORS permission are refused by require_mohits_click).
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=OTHER_ORIGINS.pattern,
        allow_methods=["*"], allow_headers=["*"],
    )
    app.state.voice_http = None  # test seam: an httpx transport standing in for ElevenLabs
    app.state.brief, app.state.phone, app.state.sweep, app.state.lessons = brief, phone, sweep, learned
    app.state.outage, app.state.task_runner = outage, task_runner
    app.state.trusted_watch = trusted_watch
    app.state.stream, app.state.spaces, app.state.router = stream, spaces, space_router
    app.state.automations, app.state.automation_runner = automations, automation_runner
    app.state.threads, app.state.turns, app.state.approvals, app.state.usage = threads, turns, approvals, usage

    app.include_router(build_status_router(engine, usage, outage, turns, threads, vault_graph, agent_graph, learned))
    app.include_router(build_mind_router(mind))
    app.include_router(build_job_router(automations, automation_runner, brief, alerts))
    app.include_router(build_channel_router(stream, threads, approvals, spaces, phone))
    app.include_router(build_thread_router(settings, threads, turns, approvals, trace))
    app.include_router(build_media_router(media))
    app.include_router(build_board_router(board))
    app.include_router(build_dashboard_router(settings, trace, usage, tokens))
    app.include_router(build_stream_router(stream, space_router, spaces, threads, engine, trace,
                                           trusted, vault.log_change, approvals))
    app.include_router(stage_live.router)  # Stop, for what Stage is doing right now; loopback-only
    app.include_router(stage_history.router)  # Stage's own run logs + Onstage journal, loopback-only

    # The built dashboard (`npm run build:served`) is served from "/" so the iPhone can use it as a home-screen
    # app over Tailscale. Mounted LAST so no API route is shadowed. Same-origin, so no CORS involved.
    if (settings.dashboard_dir / "index.html").exists():
        app.mount("/", GZipMiddleware(DashboardFiles(directory=settings.dashboard_dir, html=True), compresslevel=6), name="dashboard")
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    s = get_settings()
    if port_taken(s.server_host, s.server_port):  # before any store is opened: opening one migrates it, and the server
        log.error("port %d is taken: is Oni already running?", s.server_port)  # there may be too old to read the result
        raise SystemExit(1)
    setup_tracing()
    # uvicorn passes a SIGTERM on after its own shutdown: as an exit, not a death, so that the family is taken along
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with Family(s):
        uvicorn.run(create_app(settings=s), host=s.server_host, port=s.server_port, log_level="info")


if __name__ == "__main__":
    main()

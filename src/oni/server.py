"""Oni backend: the HTTP/SSE API the dashboard, iPhone app and CLI talk to (PLAN decision 4).

Session-centric: Threads own the transcript; a Turn runs detached on a Thread and streams
:class:`~oni.events.Event` objects over SSE; approvals are first-class resources.
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import importlib.util
import json
import logging
import mimetypes
import os
import socket
from contextlib import asynccontextmanager
from typing import IO

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from oni import quick, stage_history
from oni.activity import live_view
from oni.agent_graph import build_agent_graph
from oni.alerts import AlertService
from oni.approvals import ApprovalBroker
from oni.automations import AutomationError, AutomationRunner, AutomationStore
from oni.board import Board, BoardError
from oni.brief import BriefService
from oni.config import Settings, get_settings
from oni.dashboard_routes import attachment_note, build_router
from oni.engine.base import Engine, TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.engine.codex import CodexEngine
from oni.engine.failover import FailoverEngine
from oni.events import Event
from oni.local_only import OTHER_ORIGINS, require_local_client, require_mohits_click
from oni.media import MediaLibrary
from oni.notify import Notifier
from oni.outage import OutageMonitor
from oni.phone import PHONE_MARKER, PhoneStore
from oni.retention import Retention
from oni.router import SpaceRouter
from oni.scheduled_tasks import TaskRunner, TaskStore
from oni.scheduler import ticker
from oni.spaces import SpaceRegistry
from oni.stream import SpaceStream
from oni.stream_routes import build_stream_router
from oni.threads import ThreadStore
from oni.token_log import TokenLog
from oni.trace_store import TraceStore
from oni.tracing import setup as setup_tracing
from oni.trusted import ASKS_AS, TrustedLedger, TrustedWatch
from oni.turns import Busy, TurnManager
from oni.usage import UsageTracker
from oni.vault import Vault
from oni.vault.embed import MODEL_NAME, Embedder, NullEmbedder, SentenceEmbedder
from oni.vault_graph import VaultGraph
from oni.voice import VoiceError, credits_left, floor, start_session
from oni.writeback_sweep import WritebackSweep

log = logging.getLogger(__name__)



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


class NewTask(BaseModel):
    title: str
    column: str = "todo"
    priority: str = "medium"
    description: str = ""


class TaskPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    priority: str | None = None
    column: str | None = None
    position: int | None = None  # index within the column, for drag-and-drop


class NewAutomation(BaseModel):
    name: str
    goal: str
    hour: int | None = None  # HKT; None = run only on demand
    pre_approved: list[dict] = []  # [{"tool": "send_imessage", "recipients": ["+852..."]}]


class AutomationPatch(BaseModel):
    enabled: bool


# Appended to what the voice agent passes on: the answer is read aloud, so no markdown and no long lists.
VOICE_HINT = (
    "\n\n(This will be read aloud: answer in at most three plain spoken sentences, no markdown, no lists. "
    "Look facts about Mohit up fresh in the Vault, do not repeat earlier answers from this conversation, they may be "
    "out of date. Use at most one search and one read so you answer quickly.)"
)


class VoiceAsk(BaseModel):
    request: str
    timeout_s: float = 55.0


class AlertsPatch(BaseModel):
    enabled: bool | None = None
    quiet_start: int | None = None
    quiet_end: int | None = None
    lead_minutes: int | None = None


class BriefPatch(BaseModel):
    enabled: bool | None = None
    hour: int | None = None
    quiet_start: int | None = None
    quiet_end: int | None = None


class PhoneTurn(BaseModel):
    message: str
    thread_id: str | None = None
    location: str | None = None


class HealthSync(BaseModel):
    content: str


class ApprovalAnswer(BaseModel):
    approved: bool


def _sse(events):
    async def gen():
        async for event in events:
            yield {"event": event.type, "data": json.dumps({"data": event.data, "ts": event.ts})}

    return EventSourceResponse(gen())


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
    usage = usage or UsageTracker()
    notifier = notifier or Notifier(settings)
    outage = usage.outage = OutageMonitor(notifier, quick.probe, stand_in=usage.codex_answers)
    if engine is None:
        engine = ClaudeEngine(threads, approvals, usage, settings)
        if os.environ.get("ONI_FAILOVER", "on") != "off" and CodexEngine.available():
            engine = FailoverEngine(engine, CodexEngine(threads, approvals, usage, settings), usage)
    trace = TraceStore() if trace is None else trace
    tokens = quick.tokens = TokenLog(settings.db_path("tokens.sqlite"))
    turns = TurnManager(engine, trace, tokens)
    spaces = SpaceRegistry(settings.vault_dir)
    media = MediaLibrary(settings.media_dir, extra_roots=lambda: [(s.id, s.media_dir) for s in spaces.list()])
    board = Board()
    sweep = WritebackSweep(threads, turns, usage, trace)
    automations = AutomationStore()
    automation_runner = AutomationRunner(automations, threads, turns, usage, notifier)
    brief = BriefService(threads, turns, usage, notifier)
    alerts = AlertService(notifier)
    phone = PhoneStore()
    vault = Vault(settings.vault_dir, embedder=NullEmbedder())  # write-back only; search lives in oni-tools
    vault_graph = VaultGraph(vault)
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
                    ("automations", automation_runner.run_due, 60.0),
                    ("scheduled tasks", task_runner.run_due, 30.0),
                    ("brief", brief.run_if_due, 60.0),
                    ("alerts", alerts.check, 300.0),
                    ("retention", retention.run, 86_400.0),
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
    app.state.brief, app.state.phone, app.state.sweep = brief, phone, sweep
    app.state.outage, app.state.task_runner = outage, task_runner
    app.state.trusted_watch = trusted_watch
    app.state.stream, app.state.spaces, app.state.router = stream, spaces, space_router
    app.state.automations, app.state.automation_runner = automations, automation_runner
    app.state.threads, app.state.turns, app.state.approvals, app.state.usage = threads, turns, approvals, usage

    def thread_or_404(thread_id: str):
        t = threads.get(thread_id)
        if t is None:
            raise HTTPException(404, "unknown thread")
        return t

    # ---- health / usage -------------------------------------------------------------
    @app.get("/health")
    async def health():
        snap = usage.snapshot
        down = outage.state()
        return {
            "status": "degraded" if down else "ok",
            "outage": down,
            "engine": engine.name,
            "active_turns": turns.active(),
            "usage": {"five_hour": snap.five_hour, "seven_day": snap.seven_day,
                      "status": snap.status, "resets_at": snap.resets_at},
            "answering": "codex" if usage.codex_answers() else "claude",
            "claude_blocked": usage.claude_blocked(),  # login | rate_limit | None: why Claude would refuse a message now
            "codex": {"available": usage.stand_in, "ready": usage.codex.ready, "back_at": usage.codex.back_at,
                      "five_hour": usage.codex.five_hour, "weekly": usage.codex.weekly, "seen_at": usage.codex.seen_at or None},
            "defer_background": usage.should_defer_job(),  # automations and the brief wait
            "defer_housekeeping": usage.should_defer_background(),  # the memory pass and the Working Logs wait
        }

    # ---- automations: standing permissions, so loopback-only (a human at the Mac, never a model or the tailnet)
    local = [Depends(require_local_client)]

    @app.get("/automations", dependencies=local)
    async def list_automations():
        return [a.to_dict() for a in automations.list()]

    @app.post("/automations", status_code=201, dependencies=local)
    async def create_automation(body: NewAutomation):
        try:
            return automations.create(body.name, body.goal, body.hour, body.pre_approved).to_dict()
        except AutomationError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.patch("/automations/{aid}", dependencies=local)
    async def patch_automation(aid: str, body: AutomationPatch):
        if not automations.set_enabled(aid, body.enabled):
            raise HTTPException(404, "unknown automation")
        return automations.get(aid).to_dict()  # type: ignore[union-attr]

    @app.delete("/automations/{aid}", status_code=204, dependencies=local)
    async def delete_automation(aid: str):
        if not automations.delete(aid):
            raise HTTPException(404, "unknown automation")

    @app.get("/automations/{aid}/runs", dependencies=local)
    async def automation_runs(aid: str):
        if automations.get(aid) is None:
            raise HTTPException(404, "unknown automation")
        return automations.runs(aid)

    @app.post("/automations/{aid}/run", dependencies=local)
    async def run_automation(aid: str):
        a = automations.get(aid)
        if a is None:
            raise HTTPException(404, "unknown automation")
        r = await automation_runner.run(a, force=True)
        return {"status": r.status, "text": r.text, "error": r.error, "thread_id": r.thread_id, "tool_calls": r.tool_calls}

    # ---- proactive brief (opt-in) -----------------------------------------------------
    @app.get("/brief")
    async def brief_state():
        return {"settings": brief.settings(), "history": brief.history()}

    # ---- realtime voice (loopback-only: mints a signed URL, runs ask_oni) --------------------
    @app.get("/voice/session", dependencies=local)
    async def voice_session():
        try:
            return await start_session(app.state.voice_http)
        except VoiceError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.get("/voice/credits", dependencies=local)
    async def voice_credits():
        """Polled by the Voice tab during a call: is the balance still above the floor?"""
        try:
            left = await credits_left(app.state.voice_http)
        except VoiceError as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"credits_left": left, "floor": floor(), "low": left < floor()}

    @app.post("/voice/ask", dependencies=local)
    async def voice_ask(body: VoiceAsk):
        """The agent's ``ask_oni`` client tool: run the request as a normal Oni turn and hand back a short spoken answer."""
        request = body.request.strip().removesuffix(VOICE_HINT).strip()
        if not request:
            raise HTTPException(422, "empty request")

        async def finish() -> str:
            async for ev in stream.submit_and_follow(request, "talk", prompt=request + VOICE_HINT,
                                                     model=os.environ.get("ONI_VOICE_MODEL") or None):
                if ev.type == "approval_request":
                    return "That needs your approval. Please look at the screen."
                if ev.type == "result":
                    return (ev.data.get("text") or "Done.").strip()
                if ev.type == "error":
                    return f"That failed: {ev.data.get('message', 'unknown error')}"
            return "Done."

        try:
            text = await asyncio.wait_for(finish(), timeout=body.timeout_s)
        except TimeoutError:
            return {"text": "That is taking a while. It is still running; check the screen."}
        return {"text": text[:1500]}

    # ---- material-change alerts (opt-in, plain code, calendar only) ------------------------
    @app.get("/alerts")
    async def alerts_state():
        return {"settings": alerts.settings(), "history": alerts.history()}

    @app.patch("/alerts", dependencies=local)
    async def alerts_update(body: AlertsPatch):
        try:
            return alerts.update(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/alerts/check-now", dependencies=local)
    async def alerts_check_now():
        return await alerts.check(force=True)

    @app.delete("/alerts/history", status_code=204, dependencies=local)
    async def alerts_clear():
        alerts.delete_history()

    @app.patch("/brief", dependencies=local)
    async def brief_update(body: BriefPatch):
        try:
            return brief.update(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/brief/run-now", dependencies=local)
    async def brief_run_now():
        r = await brief.run(force=True)
        return {"status": r.status, "text": r.text, "error": r.error, "thread_id": r.thread_id}

    @app.delete("/brief/history", status_code=204, dependencies=local)
    async def brief_clear():
        brief.delete()

    @app.delete("/brief/history/{entry_id}", status_code=204, dependencies=local)
    async def brief_delete(entry_id: int):
        if not brief.delete(entry_id):
            raise HTTPException(404, "unknown entry")

    # ---- phone channel (iPhone Shortcuts). Open on the tailnet like the rest of the Mac API (ADR 0005). ----
    @app.post("/phone/turn")
    async def phone_turn(body: PhoneTurn):
        """One non-streaming turn for an Action Button / Share Sheet Shortcut: returns the reply plus any
        ``phone_actions`` for the Shortcut to execute locally. Text-only gates cannot be answered from a
        Shortcut, so an approval request is declined and reported (v1 behaviour)."""
        if not body.message.strip():
            raise HTTPException(422, "empty message")
        thread_id = None
        message = PHONE_MARKER + "\n\n" + body.message
        if body.location:
            message += f"\n\n[Current location, from the phone: {body.location}]"
        reply, actions, held, error = "", [], [], None
        async for ev in stream.submit_and_follow(body.message, "phone", prompt=message):
            if ev.type == "submitted":
                mid = ev.data["message_id"]
            elif ev.type == "phone_action":
                actions.append(ev.data)
            elif ev.type == "approval_request":
                held.append(ev.data["tool"].removeprefix("mcp__oni__"))
                approvals.resolve(ev.data["id"], False)
            elif ev.type == "result":
                reply = ev.data.get("text", "")
            elif ev.type == "error":
                error = ev.data.get("message")
        if stored := threads.message(mid):
            thread_id = stored.thread_id
        if held and not reply:
            reply = f"I held back {', '.join(sorted(set(held)))}: it needs your approval, which only works on the Mac or in the Oni app."
        return {"type": "error" if error and not reply else "message", "content": reply or (error or ""),
                "phone_actions": actions, "thread_id": thread_id}

    @app.post("/phone/health-sync")
    async def phone_health_sync(body: HealthSync):
        snap = phone.save("health", body.content)
        return {"kind": snap.kind, "synced_at": snap.synced_at}

    @app.post("/stream/cli", dependencies=local)
    async def cli_turn(body: NewTurn, space: str | None = None):
        if not body.prompt.strip():
            raise HTTPException(422, "empty message")
        if space and space != "none" and not spaces.get(space):
            raise HTTPException(404, "unknown Space")
        return _sse(stream.submit_and_follow(body.prompt, "cli", model=body.model, pinned=space))

    @app.post("/stream/{message_id}/stop", dependencies=local)
    async def stop_message(message_id: int):
        if stream.cancel_queued(message_id):
            threads.delete_message(message_id)
            return {"stopped": True}
        for space, running in stream.running().items():
            if running["message_id"] == message_id:
                return {"stopped": await stream.stop(space)}
        return {"stopped": False}

    # ---- threads --------------------------------------------------------------------
    @app.get("/threads")
    async def list_threads():
        return [t.__dict__ | {"running": turns.is_running(t.id)} for t in threads.list() if t.kind == "chat"]  # briefs, automations and memory passes are not chats

    @app.post("/threads", status_code=201)
    async def create_thread(body: NewThread):
        return threads.create(body.title, body.project_id).__dict__

    @app.patch("/threads/{thread_id}")
    async def rename_thread(thread_id: str, body: RenameThread):
        thread_or_404(thread_id)
        threads.rename(thread_id, body.title)
        return threads.get(thread_id).__dict__

    @app.delete("/threads/{thread_id}", status_code=204)
    async def delete_thread(thread_id: str):
        thread_or_404(thread_id)
        if turns.is_running(thread_id):
            raise HTTPException(409, "stop the running turn first")
        threads.delete(thread_id)

    # ---- history (full tool I/O: loopback-only) ----------------------------------------
    @app.get("/history/turns", dependencies=local)
    async def history_turns(thread_id: str | None = None, limit: int = Query(50, ge=1, le=200)):
        titles = {t.id: t.title for t in threads.list()}
        return [{**t, "thread_title": titles.get(t["thread_id"], "(deleted thread)")} for t in trace.turns(thread_id, limit)]

    # ---- live graphs (loopback-only: note names and what Oni is doing right now) ----------
    @app.get("/vault/graph", dependencies=local)
    async def vault_graph_endpoint():
        return vault_graph.get()

    @app.get("/agents/graph", dependencies=local)
    async def agents_graph_endpoint():
        return agent_graph

    @app.get("/live", dependencies=local)
    async def live():
        """Every thread's activity as small display-only events, for the Vault and agent graphs."""
        q = turns.watch()
        space_of: dict[str, str | None] = {}

        def space_for(thread_id: str) -> str | None:
            if thread_id not in space_of:
                t = threads.get(thread_id)
                space_of[thread_id] = (t.project_id or "none") if t is not None and t.kind == "space" else None
            return space_of[thread_id]

        async def gen():
            try:
                while True:
                    thread_id, event = await q.get()
                    view = live_view(event.type, event.data)
                    if view is not None:
                        data = {**view, "thread_id": thread_id, "space": space_for(thread_id)}
                        yield {"event": event.type, "data": json.dumps({"type": event.type, "data": data, "ts": event.ts})}
            finally:
                turns.unwatch(q)

        return EventSourceResponse(gen())

    @app.get("/history/trace/{turn_id}", dependencies=local)
    async def history_trace(turn_id: str):
        found = trace.turn(turn_id)
        if found is None:
            raise HTTPException(404, "no such turn")
        return found

    @app.get("/threads/{thread_id}/messages")
    async def thread_messages(thread_id: str, limit: int | None = Query(None, ge=1, le=1000)):
        thread_or_404(thread_id)
        return [m.__dict__ for m in threads.messages(thread_id, limit)]

    # ---- turns ----------------------------------------------------------------------
    @app.post("/threads/{thread_id}/turns")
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
        return _sse(run.stream(0))

    @app.get("/threads/{thread_id}/events")
    async def attach(thread_id: str, from_index: int = Query(0, ge=0, alias="from")):
        """Reattach to the latest turn of a thread: replay from ``from``, then follow live."""
        thread_or_404(thread_id)
        run = turns.run_for(thread_id)
        if run is None:
            raise HTTPException(404, "no turn has run on this thread")
        return _sse(run.stream(from_index))

    @app.post("/threads/{thread_id}/stop")
    async def stop_turn(thread_id: str):
        thread_or_404(thread_id)
        return {"stopped": await turns.stop(thread_id)}

    # ---- approvals ------------------------------------------------------------------
    @app.get("/approvals")
    async def pending_approvals():
        return [{"id": a.id, "thread_id": a.thread_id, "tool": a.tool, "input": a.input, "reason": a.reason}
                for a in approvals.pending()]

    @app.post("/approvals/{approval_id}")
    async def answer_approval(approval_id: str, body: ApprovalAnswer):
        if not approvals.resolve(approval_id, body.approved):
            raise HTTPException(404, "unknown or already resolved approval")
        return {"resolved": True, "approved": body.approved}

    # ---- media (loopback-only: lists local file paths) ------------------------------
    @app.get("/media", dependencies=[Depends(require_local_client)])
    async def list_media(kind: str | None = None, space: str | None = None, limit: int = Query(50, ge=1, le=200)):
        return [{"path": str(i.path), "kind": i.kind, **i.meta} for i in media.list(kind, limit, space)]

    @app.get("/media/file", dependencies=[Depends(require_local_client)])
    async def media_file(path: str, download: bool = False):
        found = media.find(path)
        if found is None:
            raise HTTPException(404, "no such media file")
        kind = mimetypes.guess_type(found.name)[0] or ""
        # The page and its API share this origin. A generated file must never become a page of it, so only pictures, sound and
        # video open in place, and even those may run nothing (an SVG is a document that can carry script).
        shown = kind.startswith(("image/", "audio/", "video/")) and not download
        return FileResponse(found, media_type=kind if shown else "application/octet-stream", filename=found.name,
                            content_disposition_type="inline" if shown else "attachment",
                            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox", "X-Content-Type-Options": "nosniff"})

    # ---- board ----------------------------------------------------------------------
    def board_call(fn, *a):
        try:
            return fn(*a).to_dict()
        except BoardError as e:
            raise HTTPException(404 if str(e).startswith("no task") else 422, str(e)) from None

    @app.get("/board")
    async def board_list():
        return [t.to_dict() for t in board.list()]

    @app.post("/board", status_code=201)
    async def board_add(body: NewTask):
        return board_call(board.create, body.title, body.column, body.priority, body.description)

    @app.patch("/board/{ref}")
    async def board_patch(ref: str, body: TaskPatch):
        if body.column is not None:
            board_call(board.move, ref, body.column, body.position)
        return board_call(board.update, ref, body.title, body.description, body.priority)

    @app.delete("/board/{ref}")
    async def board_delete(ref: str):
        return board_call(board.delete, ref)

    app.include_router(build_router(settings, trace, usage, tokens))
    app.include_router(build_stream_router(stream, space_router, spaces, threads, engine, trace,
                                           trusted, vault.log_change, approvals))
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
    uvicorn.run(create_app(settings=s), host=s.server_host, port=s.server_port, log_level="info")


if __name__ == "__main__":
    main()

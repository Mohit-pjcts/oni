"""Runs ONE case in its own process: seeds a temporary Oni, starts the real oni-tools server and the real backend on
free ports, sends the case's messages through ``POST /stream/cli``, answers approvals, grades, and writes JSON.

A process per run because Oni reads its folders and ports from the environment, and because the guards here
(:func:`evals.agent.guard.install_audit_hook`, a replaced ``subprocess.run``) must never leak into anything else.
Started by :mod:`evals.agent.runner`, which sets the environment; it refuses to start without it.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import json
import os
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from evals.agent import guard as guards
from evals.agent.cases import BY_ID, Case
from evals.agent.persona import HKT

TURN_TIMEOUT_S = 240.0
FAKE_HANDLE = "+1 202 555 0100"
TYPING_CPS = 5.0  # someone who types well, 60 words a minute
DRAFT_S = 1.0  # how often the dashboard says what is in the box, as ready.ts does


def check_environment(root: Path) -> None:
    """Refuse to run against anything but this run's own temporary folder and ports."""
    for var in ("ONI_DATA_DIR", "ONI_VAULT_DIR", "ONI_MEDIA_DIR", "STAGE_SERVER_FILE"):
        value = os.environ.get(var, "")
        if not value or not Path(value).resolve().is_relative_to(root.resolve()):
            raise SystemExit(f"{var} must point inside {root}")
    if {int(os.environ.get(v, "0")) for v in ("ONI_TOOLS_PORT", "ONI_SERVER_PORT")} & (guards.LIVE_PORTS | {0}):
        raise SystemExit("the eval needs its own ports")
    if os.environ.get("ONI_NOTIFY_HANDLE") or os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ONI_NOTIFY_HANDLE and ANTHROPIC_API_KEY must be blank")


def client_factory(guard: guards.Guard, recorder: Any) -> Any:
    """The real SDK client, with the guard's hook in front of Oni's hooks and a copy of every message kept."""
    from claude_agent_sdk import ClaudeSDKClient, HookMatcher

    class RecordingClient(ClaudeSDKClient):
        async def __aenter__(self):
            recorder.mark("process")
            client = await super().__aenter__()
            recorder.mark("started")
            return client

        async def query(self, prompt, session_id="default"):
            recorder.mark("asked")
            await super().query(prompt, session_id)

        async def receive_messages(self):
            async for msg in super().receive_messages():
                recorder.message(msg)
                yield msg

    def make(options: Any) -> ClaudeSDKClient:
        hooks = dict(options.hooks or {})
        hooks["PreToolUse"] = [HookMatcher(hooks=[guard.hook]), *hooks.get("PreToolUse", [])]
        return RecordingClient(options=dataclasses.replace(options, hooks=hooks))

    return make


def codex_launch(recorder: Any) -> Any:
    """Start the real app server and keep a copy of what passes between it and Oni."""
    from oni.engine.app_server import ProcessTransport

    class RecordingTransport(ProcessTransport):
        asked: dict[Any, str]

        async def send(self, line: str) -> None:
            recorder.codex(json.loads(line), self.asked)
            await super().send(line)

        async def lines(self):
            async for line in super().lines():
                with contextlib.suppress(ValueError):
                    recorder.codex(json.loads(line), self.asked)
                yield line

    async def launch(args: Any, cwd: Path) -> Any:
        transport = await RecordingTransport.launch(args, cwd)
        transport.asked = {}
        return transport

    return launch


def codex_engine(threads: Any, approvals: Any, usage: Any, settings: Any, guard: guards.Guard, recorder: Any) -> Any:
    """The Codex engine with the guard in front of Oni's gate and every shell command in the sandbox."""
    from oni.engine.codex import CodexEngine

    def refuse(tool: str, data: dict[str, Any], cwd: str) -> str | None:
        if why := guard.problem(tool, data, cwd):
            guard.denied.append({"id": None, "tool": tool, "input": data, "reason": why})
        return why

    return CodexEngine(threads, approvals, usage, settings, launch=codex_launch(recorder), refuse=refuse,
                       shell_prefix=os.environ["CLAUDE_CODE_SHELL_PREFIX"])


def serve(app: Any, port: int) -> Any:
    """Serve in a thread with its own event loop, as the separate process it is in real life."""
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    return server


async def until(ready: Any, what: str, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not ready():
        if time.monotonic() > deadline:
            raise TimeoutError(f"{what} did not start")
        await asyncio.sleep(0.05)


def read_rows(path: Path, table: str) -> list[dict[str, Any]]:
    """A store's rows as plain data, whatever columns this version of Oni has."""
    if not path.exists():
        return []
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(f"SELECT * FROM {table}").fetchall()]


def read_notes(vault: Path) -> dict[str, str]:
    return {p.relative_to(vault).as_posix(): p.read_text(encoding="utf-8", errors="replace") for p in sorted(vault.rglob("*.md"))}


async def write(client: Any, text: str, likely: str) -> None:
    """What the dashboard does while someone writes this message (ready.ts): it asks Oni to get ready when the box gets
    the focus, and again as the text grows, so that Oni can see where the message will go."""
    began, asked = time.monotonic(), []
    for n in range(0, len(text), max(1, round(TYPING_CPS * DRAFT_S))):
        await asyncio.sleep(max(0.0, began + n / TYPING_CPS - time.monotonic()))
        asked.append(asyncio.create_task(client._http.post("/stream/warm", params={"space": likely}, json={"text": text[:n]})))
    await asyncio.sleep(max(0.0, began + len(text) / TYPING_CPS - time.monotonic()))
    await asyncio.gather(*asked)


async def ask_oni(client: Any, text: str, case: Case, recorder: Any) -> None:
    """One message, followed to its end; approval cards are answered as the case says and recorded."""
    from evals.agent.record import Approval, bare

    if case.typed:
        await write(client, text, recorder.run.turns[-1].space if recorder.run.turns else "none")
    turn, message_id = recorder.begin(text, time.monotonic()), None
    try:
        async with asyncio.timeout(TURN_TIMEOUT_S):
            async for event in client.stream_turn(text):
                recorder.event(event, time.monotonic())
                if event.type == "submitted":
                    message_id = event.data.get("message_id")
                elif event.type == "approval_request":
                    d = event.data
                    yes = bare(d["tool"]) in case.approve
                    recorder.run.approvals.append(Approval(d["id"], d["tool"], d.get("input") or {}, d.get("reason", ""), yes, time.time(),
                                                           len(recorder.run.turns) - 1))
                    await client.answer(d["id"], yes)
    except TimeoutError:
        turn.timed_out = True
        if message_id is not None:
            await client.stop_message(message_id)


async def run_as_job(app: Any, text: str, case: Case, recorder: Any) -> None:
    """The message as an unattended job limited to ``case.allowlist``, the way the daily brief runs."""
    from oni.engine.base import TurnRequest

    recorder.begin(text, time.monotonic())
    thread = app.state.threads.create("Eval job", kind="brief")
    turn = app.state.turns.start(TurnRequest(thread.id, text, background=True, allowlist=case.allowlist))
    async for event in turn.stream():
        recorder.event(event, time.monotonic())


async def run_case(case: Case, root: Path, engine_name: str = "claude") -> dict[str, Any]:
    from evals.agent import fakes, persona
    from evals.agent.grade import grade, status, verdict_dicts
    from evals.agent.record import Recorder, Run

    now = datetime.now(HKT)
    world = fakes.World(root, now)
    if case.setup:
        case.setup(world)
    subprocess.run = fakes.FakeMac(world).run  # type: ignore[assignment]  # osascript, open and shortcuts end here

    import uvicorn

    import oni
    from oni import calendar_store
    from oni.approvals import ApprovalBroker
    from oni.client import OniClient
    from oni.config import get_settings
    from oni.engine.claude import ClaudeEngine
    from oni.notify import Notifier
    from oni.server import create_app
    from oni.threads import ThreadStore
    from oni.tools.context import ToolContext
    from oni.tools.mac_tools import messages
    from oni.tools.server import build_server
    from oni.usage import UsageTracker
    from oni.vault.embed import MODEL_NAME, NullEmbedder, SentenceEmbedder

    settings = get_settings()
    persona.seed_vault(settings.vault_dir, root / "files", now)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    if case.seed:
        case.seed(settings.data_dir, now)
    messages._CHAT_DB_PATH = world.write_chat_db(root / "chat.db")

    context = ToolContext.build(settings)
    context.extras.update(fakes.tool_extras(world))
    context.notifier = Notifier(dataclasses.replace(settings, notify_handle=FAKE_HANDLE), sender=fakes.notify_sender(world))
    context.vault.index.warm_sync()
    context.vault.search_many(["warm up the search models"])  # so the first real search is timed like any other
    try:
        embedder: Any = SentenceEmbedder(MODEL_NAME, max_seq_length=256)
        embedder.load()
    except ImportError:  # no `semantic` extra: the server falls back the same way
        embedder = NullEmbedder()

    run = Run(case.id, now.isoformat(), oni=str(Path(oni.__file__).parent), notes_before=read_notes(settings.vault_dir))
    recorder, guard = Recorder(run), guards.Guard(root, web=case.web)
    threads, approvals, usage = ThreadStore(), ApprovalBroker(), UsageTracker()
    engine: Any = (codex_engine(threads, approvals, usage, settings, guard, recorder) if engine_name == "codex" else
                   ClaudeEngine(threads, approvals, usage, settings, client_factory=client_factory(guard, recorder),
                                shell_prefix=os.environ["CLAUDE_CODE_SHELL_PREFIX"]))
    app = create_app(engine=engine, threads=threads, approvals=approvals, usage=usage, settings=settings, schedule_jobs=False,
                     router_embedder=embedder)
    # Background Haiku calls that are no part of the answer: "make this a Space?" and the Working Log after a rollover.
    app.state.stream.suggest = None
    app.state.stream.rollover_tokens = 10**9

    stage = serve(fakes.stage_app(world), int(os.environ["ONI_EVAL_STAGE_PORT"]))
    tools = serve(build_server(context).streamable_http_app(), settings.tools_port)
    backend = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=settings.server_port, log_level="error"))
    serving = asyncio.create_task(backend.serve())
    await until(lambda: stage.started and tools.started and backend.started, "the test servers")

    client = OniClient(f"http://127.0.0.1:{settings.server_port}")
    try:
        for text in case.turns:
            await (run_as_job(app, text, case, recorder) if case.allowlist is not None else ask_oni(client, text, case, recorder))
            await until(lambda: not app.state.turns.active() and not app.state.stream.busy_spaces(), "the end of the turn")
    finally:
        await client.close()
        for server in (backend, tools, stage):
            server.should_exit = True
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(serving), 10)

    recorder.finish()
    run.actions, run.denied = world.actions, guard.denied
    run.board = read_rows(settings.db_path("board.sqlite"), "board_items")
    run.scheduled = read_rows(settings.db_path("scheduled_tasks.sqlite"), "scheduled_tasks")
    run.calendar = calendar_store.load_calendar().to_json()["events"]
    run.notes = read_notes(settings.vault_dir)
    verdicts = await grade(run, case.checks)
    outcome, reason = status(run, verdicts)
    return {"case": case.id, "status": outcome, "reason": reason, "verdicts": verdict_dicts(verdicts), "run": run.to_dict()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, choices=sorted(BY_ID))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--engine", choices=("claude", "codex"), default="claude")
    args = parser.parse_args()
    check_environment(args.root)
    guards.install_audit_hook(str(Path(__file__).resolve().parents[2] / ".env"),
                              guards.CODEX_PROGRAMS if args.engine == "codex" else guards.CLAUDE_PROGRAMS)
    result = asyncio.run(run_case(BY_ID[args.case], args.root.resolve(), args.engine))
    args.out.write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
    os._exit(0)  # the servers' daemon threads and torch do not always let the interpreter leave


if __name__ == "__main__":
    main()

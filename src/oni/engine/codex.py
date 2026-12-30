"""Codex as a full second engine, on the ChatGPT plan, for when Claude cannot answer (:mod:`oni.engine.failover`).

Codex thinks; Oni does. Every tool Codex has is one Oni handed it, so every call comes back here and passes the same gate
as Claude's (:mod:`oni.engine.gate`): email sends wait for Mohit's click, standing email permissions require a trusted session, the web is only for the
researcher. Codex's own shell, plugins and MCP servers are off (:mod:`oni.engine.app_server`).

A turn is one throwaway Codex session. Oni's transcript is the memory, replayed into each turn, so moving between the
engines loses nothing in either direction.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

from oni import lessons
from oni.activity import result_text, vault_touch, worked
from oni.approvals import ApprovalBroker
from oni.config import Settings, get_settings
from oni.engine import second_wind
from oni.engine.app_server import AppServer, CodexError, Launch
from oni.engine.base import (
    STOPPED,
    DoneCall,
    Handover,
    TurnRequest,
    follow,
    record_user,
    take_carryover,
)
from oni.engine.builtins import SCHEMAS as BUILTINS
from oni.engine.builtins import Builtins, Output
from oni.engine.gate import Gate
from oni.engine.record import TurnRecord, close_books, handover_text
from oni.engine.research import bundled_models, research
from oni.engine.toolbox import FIND, RESEARCH, Mistake, OniTools, Toolbox, ToolServer
from oni.events import Event
from oni.outage import ENGINE, RATE_LIMIT
from oni.phone import action_for
from oni.policy import ONI_PREFIX, WEB_PREFIX, TurnState, hard_to_undo
from oni.threads import ThreadStore
from oni.token_log import codex_use
from oni.trusted import TrustedLedger
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
MAX_CALLS = 80  # Claude stops after 40 steps, and a step can hold several calls
ITEMS = {"userMessage", "agentMessage", "reasoning", "dynamicToolCall", "contextCompaction"}
CLAUDE_MODELS = ("haiku", "sonnet", "opus", "fable", "claude")  # names a request may carry that mean nothing to Codex
SPOKEN = {"talk", "phone"}  # somebody is waiting to hear the answer
# Calls that only look. Doing one twice is harmless; anything else Claude already did is not done again.
_LOOKS = {"Read", "Glob", "Grep", RESEARCH, FIND}
_LOOK_WORDS = {"search", "read", "list", "get", "events", "freebusy", "now", "status", "look", "screenshot", "credits", "info", "ls"}


def only_looks(name: str) -> bool:
    return name in _LOOKS or (name.startswith(ONI_PREFIX) and bool(_LOOK_WORDS & set(name.removeprefix(ONI_PREFIX).split("_"))))


def _essence(name: str, data: Any) -> Any:
    """What makes two calls the same: engines differ in the empty arguments and the descriptions they add."""
    if not isinstance(data, dict):
        return data
    return data.get("command") if name == "Bash" else {k: v for k, v in data.items() if v not in (None, "", [], {})}


class _Turn:
    """One running turn: its gate, its tools, and what it has said."""

    def __init__(self, engine: CodexEngine, request: TurnRequest, state: TurnState, cwd: Path) -> None:
        self.engine, self.request, self.state, self.cwd = engine, request, state, cwd
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.record = TurnRecord()
        self.gate = Gate(state, engine.approvals, engine.threads, self.emit, TrustedLedger(engine.settings.vault_dir))
        self.builtins = Builtins(cwd, engine.shell_prefix)
        self.box = Toolbox([], request.allowlist)
        self.server: ToolServer | None = None
        self.task: asyncio.Task[None] | None = None
        self.ended: str | None = None  # how it is over: "" with an answer, otherwise what went wrong
        self.calls = 0
        self.lookups: list[tuple[str, dict[str, Any]]] = []  # (model, tokens) of each web lookup, for the Cost tab
        self._one_at_a_time = asyncio.Lock()  # nothing else runs while Mohit is being asked

    async def emit(self, event: Event) -> None:
        self.record.note(event)
        self.queue.put_nowait(event)

    async def on_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        """Codex calls a tool."""
        call_id = f"codex_{params.get('callId') or uuid.uuid4().hex}"
        async with self._one_at_a_time:
            if self.state.stopped:
                out = Output("Mohit stopped this turn.", ok=False)
            elif self.calls >= MAX_CALLS:
                out = Output("That is the most calls one turn may make. Answer now with what you have.", ok=False)
            else:
                self.calls += 1
                out = await self._call(call_id, params.get("tool"), params.get("arguments"))
        content = [{"type": "inputText", "text": out.text or "(no output)"}] + [{"type": "inputImage", "imageUrl": i} for i in out.images]
        return {"success": out.ok, "contentItems": content}

    async def _call(self, call_id: str, name: Any, args: Any) -> Output:
        call = self.box.resolve(name, args)
        if isinstance(call, Mistake):
            if call.name:
                await self.emit(Event("tool_use", {"id": call_id, "name": call.name, "input": call.args, "agent": None}))
                await self.emit(Event("tool_result", {"id": call_id, "ok": False, "ran": False, "preview": call.message[:400]}))
            return Output(call.message, ok=False)
        real, data = call.name, call.args
        if real in BUILTINS:
            data = self.builtins.settle(real, data)
        shown = "ToolSearch" if real == FIND else real  # what Claude's finder is called in the trace and the graph
        await self.emit(Event("tool_use", {"id": call_id, "name": shown, "input": data, "agent": None}))
        out, ran = await self._gated(call_id, shown, data)
        if ran:
            await self.gate.after(real, data, out.text, ok=out.ok)
        if ran and out.ok and (action := action_for(real, data)) is not None:
            await self.emit(Event("phone_action", action))
        await self.emit(Event("tool_result", {"id": call_id, "ok": worked(real, out.ok, result_text(out.text)), "ran": ran, "preview": out.text[:400] + ("…" if len(out.text) > 400 else "")}))
        if ran and out.ok and (touch := vault_touch(real, data, result_text(out.text), self.engine.settings.vault_dir)):
            await self.emit(Event("vault_touch", {**touch, "agent": None}))
        return out

    async def _gated(self, call_id: str, name: str, data: dict[str, Any]) -> tuple[Output, bool]:
        """Run the call if it may. The second value is whether it ran at all."""
        if self.engine.refuse and (why := self.engine.refuse(name, data, str(self.cwd))):
            return Output(why, ok=False), False
        refused, ask = self._already_made(name, data)
        if why := refused or self.gate.refuses(name, data) or self.builtins.cannot_work(name, data):
            return Output(why, ok=False), False
        ruling = await self.gate.before(name, data, call=call_id, ask=ask)
        if not ruling.allowed:
            return Output(ruling.message, ok=False), False
        try:
            return await self._run(call_id, name, data if ruling.input is None else ruling.input), True
        except Exception as exc:
            log.exception("%s failed", name)
            return Output(f"Error: {str(exc) or type(exc).__name__}. It may have run all the same: check before you try again.", ok=False), True

    def _already_made(self, name: str, data: dict[str, Any]) -> tuple[str | None, str | None]:
        """The handover text says what Claude did. This makes sure of it for the very same call: why it must not run again,
        or why Mohit has to say yes to it first. An error does not prove that nothing went out."""
        same = [] if self.request.handover is None or only_looks(name) else [
            call for call in self.request.handover.calls if call.name == name and _essence(name, call.input) == _essence(name, data)]
        for call in same:
            if call.outcome in ("worked", "unknown"):
                return f"Not run: Claude already made this exact call before you took over ({call.outcome}). {call.said}".strip(), None
        failed = next((call for call in same if call.outcome == "failed" and hard_to_undo(name)), None)
        return None, None if failed is None else f"Claude already tried exactly this and it reported an error ({failed.said[:200]}). It may have gone through all the same."

    async def _run(self, call_id: str, name: str, data: dict[str, Any]) -> Output:
        if name in BUILTINS:
            return await self.builtins.run(name, data)
        if name == "ToolSearch":
            return Output(self.box.find(data["query"]))
        if name == RESEARCH:
            return await self._research(call_id, data["prompt"])
        assert self.server is not None  # the toolbox only knows oni-tools when it is connected
        return await self.server.call(name.removeprefix(ONI_PREFIX), data)

    async def _research(self, call_id: str, question: str) -> Output:
        self.gate.read_outside()

        async def seen(item: dict[str, Any]) -> None:
            action = item.get("action") if isinstance(item.get("action"), dict) else {}
            url = action.get("url")  # type: ignore[union-attr]
            search = {"id": f"{call_id}_{item.get('id')}", "agent": call_id}
            name = WEB_PREFIX + item["tool"] if item.get("tool") else "WebFetch" if url else "WebSearch"
            await self.emit(Event("tool_use", {**search, "name": name, "input": item["input"] if item.get("tool") else {"url": url} if url else {"query": item.get("query") or ""}}))
            await self.emit(Event("tool_result", {"id": search["id"], "ok": True, "preview": ""}))

        try:
            return Output(await research(question, launch=self.engine.launch, models=self.engine.models, seen=seen,
                                         on_limits=self.engine.usage.codex.update, used=self.lookups))
        except CodexError as exc:
            return Output(f"Error: {exc}", ok=False)


class CodexEngine:
    """Runs turns through ``codex app-server``. The keyword arguments replace the outside world in tests and evals."""

    name = "codex"

    def __init__(self, threads: ThreadStore, approvals: ApprovalBroker, usage: UsageTracker, settings: Settings | None = None, *,
                 launch: Launch | None = None, tools: Callable[[str, str | None], ToolServer] = OniTools,
                 models: Callable[[], Awaitable[list[dict[str, Any]]]] = bundled_models, shell_prefix: str | None = None,
                 refuse: Callable[[str, dict[str, Any], str], str | None] | None = None) -> None:
        self.threads, self.approvals, self.usage = threads, approvals, usage
        self.settings = settings or get_settings()
        self.launch, self.tools, self.models, self.shell_prefix, self.refuse = launch, tools, models, shell_prefix, refuse
        self._turns: dict[str, _Turn] = {}  # thread id -> its running turn

    @staticmethod
    def available() -> bool:
        return shutil.which("codex") is not None

    # ---- a turn -------------------------------------------------------------------------------------------------

    def _prompt(self, thread_id: str, request: TurnRequest, carry: str) -> str:
        """The message with everything before it. Codex keeps no session, so each turn gets the conversation again."""
        upto = request.user_message_id
        prior = [m for m in self.threads.messages(thread_id) if upto is None or m.id < upto]
        parts = [request.preamble or ""]
        if prior:
            parts.append("Earlier conversation in this session, for context:\n\n"
                         + self.threads.replay_prompt(thread_id, upto=(upto - 1) if upto else None))
        parts.append(carry.removesuffix("\n\n---\n"))
        parts.append(f"New message from Mohit:\n{request.prompt}")
        if request.handover:
            parts.append(handover_text(request.handover))
        return "\n\n---\n".join(p for p in parts if p)

    @staticmethod
    def _model(request: TurnRequest) -> str | None:
        """None is the model Mohit chose in Codex."""
        if request.model and not request.model.lower().startswith(CLAUDE_MODELS):
            return request.model
        return os.environ.get("ONI_CODEX_MODEL") or None

    async def run_turn(self, request: TurnRequest) -> AsyncGenerator[Event]:
        thread = self.threads.get(request.thread_id)
        if thread is None:
            yield Event("error", {"message": f"unknown thread {request.thread_id}", "kind": "client"})
            return
        prompt = self._prompt(thread.id, request, take_carryover(self.threads, thread, request))
        record_user(self.threads, thread.id, request)
        cwd = Path(request.cwd) if request.cwd else self.settings.data_dir / "scratch"
        cwd.mkdir(parents=True, exist_ok=True)
        cwd = cwd.resolve()
        state = TurnState(thread.id, pre_approved=request.pre_approved, allowlist=request.allowlist, cwd=str(cwd), outside=bool(thread.outside))
        for reason in thread.taint_reasons:  # the session's taint carries into every turn, whichever engine read the text
            state.mark(reason)
        turn = _Turn(self, request, state, cwd)
        self._turns[thread.id] = turn
        await turn.emit(Event("turn_started", {"thread_id": thread.id, "engine": self.name, "model": self._model(request) or "default"}))
        turn.task = asyncio.create_task(self._drive(turn, prompt))  # before the first event is out: Stop needs it
        try:
            async with contextlib.aclosing(follow(turn.task, turn.queue, lambda: state.stopped)) as events:
                async for event in events:
                    yield event
        finally:
            close_books(self.threads, request, turn.record, turn.ended, state.stopped)
            if self._turns.get(thread.id) is turn:  # not the next turn's: it may have started on this one's result
                self.approvals.deny_all(thread.id)
                self._turns.pop(thread.id, None)

    async def _drive(self, turn: _Turn, prompt: str) -> None:
        try:
            async with contextlib.AsyncExitStack() as stack:
                await self._converse(turn, prompt, stack)
        except asyncio.CancelledError:
            if not turn.state.stopped:
                raise
            await self._failed(turn, CodexError("stopped"))
        except CodexError as exc:
            await self._failed(turn, exc)
        except Exception as exc:  # Oni's own code: surface it, never crash the server
            log.exception("codex engine failed")
            await self._failed(turn, CodexError(str(exc) or type(exc).__name__))

    async def _failed(self, turn: _Turn, exc: CodexError) -> None:
        if turn.ended is not None:  # the answer is out; only the cleaning up went wrong
            return
        await self.approvals.withdraw_all(turn.state.thread_id, turn.emit)
        if turn.state.stopped:
            turn.ended = "Mohit stopped it"
            await turn.emit(Event("error", dict(STOPPED)))
            return
        turn.ended = f"Codex failed ({exc})"
        resets_at = (exc.resets_at or self.usage.codex.resets_at()) if exc.kind == RATE_LIMIT else None
        if exc.kind != ENGINE:  # at its limit or signed out: the next turn would fail the same way
            self.usage.codex.failed(resets_at)
        await turn.emit(Event("error", {"message": str(exc), "kind": exc.kind, "resets_at": resets_at}))

    async def _connect(self, turn: _Turn, stack: contextlib.AsyncExitStack[Any]) -> str:
        """Give the turn its oni-tools. Returns a line for the model if they are missing."""
        server = self.tools(self.settings.tools_url, turn.request.space)
        try:
            turn.server = await stack.enter_async_context(server)
        except (OSError, TimeoutError) as exc:
            log.warning("codex runs without oni-tools: %s", exc or type(exc).__name__)
            return "\n\nOni's tool server is not reachable right now: you have no Vault, messages or calendars. Say so if it matters."
        turn.box = Toolbox(turn.server.tools, turn.request.allowlist)
        return ""

    def _learned(self, request: TurnRequest) -> str:
        if request.allowlist is not None:
            return ""
        thread = self.threads.get(request.thread_id)
        return lessons.learned(self.settings.data_dir, self.settings.vault_dir, thread.created_at if thread else None)

    async def _converse(self, turn: _Turn, prompt: str, stack: contextlib.AsyncExitStack[Any]) -> None:
        request, thread_id = turn.request, turn.request.thread_id
        missing = await self._connect(turn, stack)
        app = await stack.enter_async_context(await AppServer.start((), turn.cwd, self.launch))
        app.on_tool, app.on_limits = turn.on_tool, self.usage.codex.update
        await app.check_plan(look=not self.usage.codex.plenty)
        codex_thread = await app.thread({
            "isolatedDynamicTools": True,
            "baseInstructions": (PROMPTS / "main.md").read_text(encoding="utf-8") + self._learned(request),
            "developerInstructions": (PROMPTS / "codex.md").read_text(encoding="utf-8") + missing,
            "dynamicTools": turn.box.specs(),
        })
        effort = os.environ.get("ONI_CODEX_EFFORT") or ("low" if request.background or request.channel in SPOKEN else "medium")
        # Whatever Codex does from here on, a session of Claude's knows nothing of it: the next turn, on either engine, starts
        # from Oni's transcript. Also when this one fails.
        self.threads.set_session(thread_id, self.name, None)
        texts: list[str] = []
        async for method, body in self._until_done(turn, app, codex_thread, prompt, effort, texts):
            item = body.get("item") or {}
            if method == "item/agentMessage/delta" and body.get("delta"):
                await turn.emit(Event("text_delta", {"text": str(body["delta"]), "agent": None}))
            elif method == "item/completed" and item.get("type") == "agentMessage" and str(item.get("text") or "").strip():
                texts.append(item["text"])
                await turn.emit(Event("text", {"text": item["text"], "agent": None}))
            elif method == "item/completed" and item.get("type") == "reasoning" and (summary := "\n\n".join(item.get("summary") or [])):
                await turn.emit(Event("thinking", {"text": summary, "agent": None}))
            elif method == "thread/tokenUsage/updated":
                self._context(thread_id, body)
        if turn.state.stopped:
            raise CodexError("stopped")
        if not texts:
            raise CodexError("Codex stopped without an answer")
        self.usage.codex.worked()
        self.threads.append(thread_id, "assistant", texts[-1], engine=self.name, channel=request.channel, turn_id=request.turn_id,
                            reply_to=request.user_message_id)
        turn.ended = ""
        await turn.emit(Event("result", {"text": texts[-1], "session_id": None, "is_error": False, "cost_usd": None, "turns": len(texts),
                                         "tokens": codex_use([(app.model, app.tokens), *turn.lookups])}))

    async def _until_done(self, turn: _Turn, app: AppServer, codex_thread: str, prompt: str, effort: str,
                          texts: list[str]) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """The turn, and once or twice more when the answer gives up too early (:mod:`oni.engine.second_wind`)."""
        ask: str | None = prompt
        while ask:
            async for note in app.turn(codex_thread, ask, ITEMS, effort=effort, model=self._model(turn.request)):
                yield note
            ask = second_wind.nudge(turn.state, texts[-1]) if texts else None

    def _context(self, thread_id: str, body: dict[str, Any]) -> None:
        """The size of the prompt so far, which decides when a Space's session rolls over (and its taint ends)."""
        with contextlib.suppress(AttributeError, TypeError, ValueError):  # bookkeeping never ends a turn
            if size := int(((body.get("tokenUsage") or {}).get("last") or {}).get("inputTokens") or 0):
                self.threads.set_context_tokens(thread_id, size)

    # ---- Mohit's buttons ----------------------------------------------------------------------------------------

    def untaint(self, thread_id: str) -> int:
        """Mohit's Untaint click: clear the session's taint and release approvals that only taint caused."""
        self.threads.clear_taint(thread_id)
        if (turn := self._turns.get(thread_id)) is not None:
            turn.state.tainted = False
            turn.state.taint_reasons.clear()
        return self.approvals.release_taint(thread_id)

    async def stop(self, thread_id: str) -> bool:
        """End the turn now: nothing waiting is run, and Codex and whatever command it started are killed."""
        turn = self._turns.get(thread_id)
        if turn is None or turn.ended is not None:
            self.approvals.deny_all(thread_id)
            return False
        first, turn.state.stopped = not turn.state.stopped, True  # before denying: a denied call goes on at once
        self.approvals.deny_all(thread_id)
        if first and turn.task is not None:  # a second press must not cut the cleaning up short
            turn.task.cancel()
        return True


__all__ = ["CodexEngine", "DoneCall", "Handover", "handover_text"]

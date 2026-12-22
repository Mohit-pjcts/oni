"""Claude engine: the Agent SDK on the claude.ai subscription.

Responsibilities:
- build isolated :class:`ClaudeAgentOptions` (no inherited plugins/MCP servers/settings,
  billing keys stripped, oni-tools mounted over HTTP, a ``researcher`` quarantine subagent);
- keep a Space's process alive between its messages (:mod:`oni.engine.live`);
- wire the taint gate: a PostToolUse hook marks the turn tainted, ``can_use_tool`` asks;
- translate SDK messages into Oni :class:`~oni.events.Event` objects;
- keep the Thread's transcript and ``session_id`` current so turns resume cheaply and a
  lost session or an engine switch can be rebuilt from Oni's own transcript;
- say what kind of failure a failed turn was, and report whether Claude itself works to the
  outage monitor (:mod:`oni.outage`).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from weakref import WeakValueDictionary

from claude_agent_sdk import (
    AgentDefinition,
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import McpHttpServerConfig

from oni.activity import result_text, vault_touch
from oni.approvals import ApprovalBroker
from oni.config import Settings, engine_env, get_settings
from oni.engine.base import TurnRequest, record_user, take_carryover
from oni.engine.live import LiveProcess, LiveProcesses
from oni.events import Event
from oni.outage import ENGINE, OUTAGE_KINDS, RATE_LIMIT, failure_kind
from oni.phone import action_for
from oni.policy import UNTRUSTED_BUILTINS, TurnState, decide, taint_reason
from oni.spaces import load_trusted
from oni.threads import ThreadStore
from oni.tools.stage_tools import final_screen_input
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
_DONE = object()

# The built-in tools Oni uses. The rest of Claude Code's set only costs tokens, and AskUserQuestion shows a card Mohit
# never sees. The web tools are here for the researcher subagent; the hook below keeps the main agent off them.
BUILTINS = ["Bash", "Read", "Write", "Edit", "Glob", "Grep", "Agent", "ToolSearch", "WebSearch", "WebFetch"]
CLI_ENV = {
    "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",  # Claude Code's own skills: 2,400 tokens Oni has no use for
    "CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1",  # the only subagent is the researcher, which has nothing but the web
    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",  # nothing may outlive its turn (see pre_tool_use)
}

FILING = "mcp__oni__vault_writeback"
DEFAULT_MODEL = "sonnet"
BACKGROUND_MODEL = "haiku"
MAX_TURNS = 40


def _prompt(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8")


def _preview(content: Any, limit: int = 400) -> str:
    text = content if isinstance(content, str) else str(content)
    return text if len(text) <= limit else text[:limit] + "…"


@dataclass
class _Progress:
    """What one turn's messages have said so far."""

    texts: list[str] = field(default_factory=list)  # the main agent's words
    lead: list[str] = field(default_factory=list)  # what it had said before it only filed something, see reply()
    calls: set[str] = field(default_factory=set)  # the tools it called since its latest words
    error: str | None = None  # the SDK's error kind of the main agent's latest message, None once a later one is fine
    error_text: str = ""  # that message's text: the CLI's words, not Oni's
    ended: bool = False  # a result arrived
    failed: bool = False  # and it was an error
    doing: tuple[str, str | None] | None = None  # the latest "doing" event, so that it is not repeated
    handling: bool = False  # Oni's own code is running, so an exception now is not Claude's

    def say(self, text: str) -> None:
        if FILING in self.calls and self.calls <= {FILING, "ToolSearch"} and self.texts:
            self.lead.append(self.texts[-1])
        elif self.calls:
            self.lead.clear()
        self.calls.clear()
        self.texts.append(text)

    def reply(self, last: str | None) -> str:
        """The turn's reply. The SDK's result holds only the last message; when that came after nothing but filing a note
        ("Saved to your Inbox."), the answer is in the message before it and must not be lost."""
        return "\n\n".join([*self.lead, last]) if last else "\n\n".join(self.texts)


class ClaudeEngine:
    """Runs turns through the Claude Agent SDK."""

    name = "claude"

    def __init__(
        self,
        threads: ThreadStore,
        approvals: ApprovalBroker,
        usage: UsageTracker,
        settings: Settings | None = None,
        client_factory: Callable[..., Any] = ClaudeSDKClient,
    ) -> None:
        self.threads = threads
        self.approvals = approvals
        self.usage = usage
        self.settings = settings or get_settings()
        self._client_factory = client_factory
        self._running: dict[str, LiveProcess] = {}
        self._live = LiveProcesses()
        # Two turns of one session never use it at the same time, not even while the first one is only cleaning up.
        self._sessions: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._phone_pending: dict[str, dict[str, Any]] = {}  # tool_use id -> action, until its result arrives
        self._calls: dict[str, tuple[str, Any, Any]] = {}  # tool_use id -> (name, input, agent), until its result arrives
        self._states: dict[str, TurnState] = {}  # thread id -> the running turn's gate state (for Untaint)
        self._requests: dict[str, TurnRequest] = {}  # thread id -> the running turn's request
        self._stopping: set[str] = set()  # threads whose running turn Mohit stopped: its errors mean nothing

    # ------------------------------------------------------------------ options

    def build_options(
        self,
        state: TurnState,
        emit: Callable[[Event], Any],
        resume: str | None,
        model: str,
        cwd: str | None = None,
        space: str | None = None,
        watched: bool = True,
    ) -> ClaudeAgentOptions:
        """Isolated options for one turn. Pure apart from reading prompt files."""
        scratch = Path(cwd) if cwd else self.settings.data_dir / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        trusted = load_trusted(self.settings.vault_dir)

        async def pre_tool_use(input_data, tool_use_id, context):
            # Quarantine: only the researcher subagent may touch the web.
            if input_data.get("tool_name") in UNTRUSTED_BUILTINS and not input_data.get("agent_id"):
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            "The main agent has no web access. Delegate this to the "
                            "`researcher` subagent and use its summary."
                        ),
                    }
                }
            # A turn ends when the main agent stops talking, and a background subagent's result would arrive after
            # that with nowhere to go (a scheduled weather text and a Japan-trip board task both stopped at "I'll
            # do it once the researcher reports back"). Subagents must run in the foreground so the turn waits.
            if input_data.get("tool_name") in ("Agent", "Task") and (input_data.get("tool_input") or {}).get("run_in_background"):
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": "Do not run subagents in the background: call it again without "
                                                    "run_in_background and wait for its result in this turn.",
                    }
                }
            return {}

        async def post_tool_use(input_data, tool_use_id, context):
            if input_data.get("agent_id"):  # a quarantine reader: its raw reads stay isolated
                return {}
            reason = taint_reason(input_data.get("tool_name", ""), input_data.get("tool_input"),
                                  response=input_data.get("tool_response"), trusted=trusted)
            if reason:
                first = state.mark(reason)
                self.threads.add_taint(state.thread_id, reason)  # taint lasts for the session, not the turn
                if first:
                    await emit(Event("taint", {"tool": input_data.get("tool_name"), "reason": reason}))
            return {}

        async def can_use_tool(tool_name, tool_input, ctx):
            if tool_name in UNTRUSTED_BUILTINS and not ctx.agent_id:
                return PermissionResultDeny(
                    message="The main agent has no web access; use the `researcher` subagent."
                )
            decision = decide(tool_name, tool_input, state)
            if decision.kind == "allow":
                return PermissionResultAllow()
            if decision.kind == "deny":
                return PermissionResultDeny(message=decision.reason)
            if tool_name.endswith("iphone_confirm"):
                # Show what Stage itself says the final screen is, and pin the approval to that exact screen.
                try:
                    tool_input = await final_screen_input(tool_input)
                except Exception as exc:  # noqa: BLE001 - fail closed: if the screen cannot be shown, the tap must not happen
                    return PermissionResultDeny(message=f"Cannot confirm: {exc}")
            answer = await self.approvals.request(
                state.thread_id,
                tool_name,
                tool_input,
                decision.reason,
                emit,
                voice_approvable=decision.voice_approvable,
                taint_only=decision.taint_only,
            )
            if answer:
                return PermissionResultAllow(updated_input=tool_input)
            return PermissionResultDeny(message=answer.value)

        headers = {"X-Oni-Space": space} if space else {}
        if state.allowlist is not None:  # without ToolSearch every schema is sent, so offer only what the job may call
            headers["X-Oni-Tools"] = ",".join(state.allowlist) or "none"
        oni_tools: McpHttpServerConfig = {"type": "http", "url": self.settings.tools_url, "headers": headers}
        return ClaudeAgentOptions(
            model=model,
            system_prompt=_prompt("main.md"),
            permission_mode="default",
            # An allowlisted (read-only) job gets NO built-in tools at all: the CLI auto-approves some read-only
            # shell commands without ever calling can_use_tool, so a callback-only denial would leak.
            tools=[] if state.allowlist is not None else BUILTINS,
            can_use_tool=can_use_tool,
            # Session-only Claude Code schedulers silently lose the task (a 1:00am call never ran); use schedule_task.
            disallowed_tools=["CronCreate", "CronDelete", "CronList", "ScheduleWakeup", "RemoteTrigger"],
            hooks={
                "PreToolUse": [HookMatcher(hooks=[pre_tool_use])],
                "PostToolUse": [HookMatcher(hooks=[post_tool_use])],
            },
            # The Space header lets oni-tools file media under that Space's Oni/media/ (it resolves the
            # folder from its own registry; no path travels in the header).
            mcp_servers={"oni": oni_tools},
            strict_mcp_config=True,  # ignore plugin / claude.ai / user MCP servers
            setting_sources=[],  # ignore ~/.claude settings, hooks, skills, CLAUDE.md
            agents={
                "researcher": AgentDefinition(
                    description=(
                        "Searches the web and reads pages in isolation, then returns a short "
                        "factual summary with source URLs. Use for ANY internet lookup."
                    ),
                    prompt=_prompt("researcher.md"),
                    tools=["WebSearch", "WebFetch"],
                    model="sonnet",
                    background=False,  # the turn must wait for the answer (see pre_tool_use)
                )
            },
            resume=resume,
            max_turns=MAX_TURNS,
            cwd=str(scratch),
            env=engine_env() | CLI_ENV,
            include_partial_messages=watched,  # nobody watches a background job write
        )

    # ------------------------------------------------------------------ turns

    async def run_turn(self, request: TurnRequest) -> AsyncIterator[Event]:
        thread = self.threads.get(request.thread_id)
        if thread is None:
            yield Event("error", {"message": f"unknown thread {request.thread_id}", "kind": "client"})
            return

        upto = request.user_message_id
        prior = [m for m in self.threads.messages(thread.id) if upto is None or m.id < upto]
        resume = thread.session_id if thread.engine == self.name else None
        prompt = request.prompt
        if resume is None and prior:
            # No session to resume (new engine, or a lost session): rebuild from our transcript.
            prompt = (
                (f"{request.preamble}\n\n---\n" if request.preamble else "")
                + "Earlier conversation in this session, for context:\n\n"
                + self.threads.replay_prompt(thread.id, upto=(upto - 1) if upto else None)
                + "\n\n---\nNew message from Mohit:\n"
                + request.prompt
            )
        elif resume is None and request.preamble:
            prompt = f"{request.preamble}\n\n---\nNew message from Mohit:\n{request.prompt}"
        if carry := take_carryover(self.threads, thread):
            prompt = carry + prompt
        record_user(self.threads, thread.id, request)

        queue: asyncio.Queue[Any] = asyncio.Queue()

        async def emit(event: Event) -> None:
            await queue.put(event)

        state = TurnState(thread.id, pre_approved=request.pre_approved, allowlist=request.allowlist)
        for reason in thread.taint_reasons:  # the session's taint carries into every turn until rollover/Untaint
            state.mark(reason)
        self._states[thread.id] = state
        self._requests[thread.id] = request
        self._stopping.discard(thread.id)
        model = self._model(request)
        options = self.build_options(state, emit, resume, model, cwd=request.cwd, space=request.space,
                                     watched=not request.background)
        await emit(Event("turn_started", {"thread_id": thread.id, "engine": self.name, "model": model}))
        # Only a conversation has a next message worth waiting for. A task with sends approved in advance, or a job, gets a
        # process of its own that ends with it.
        keep = thread.kind == "space" and not request.background and not request.pre_approved and request.allowlist is None
        task = asyncio.create_task(self._drive(prompt, options, state, emit, keep))
        try:
            while True:
                item = await queue.get()
                if item is _DONE:
                    break
                yield item
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            # Clean up only what is still THIS turn's: the next turn on the same session may already have started
            # (its caller sees our ``result`` event before this generator finishes), and must keep its state.
            if self._requests.get(thread.id) is request:
                self.approvals.deny_all(thread.id)
                self._running.pop(thread.id, None)
                self._states.pop(thread.id, None)
                self._requests.pop(thread.id, None)
                self._stopping.discard(thread.id)

    @staticmethod
    def _model(request: TurnRequest) -> str:
        return request.model or (BACKGROUND_MODEL if request.background else os.environ.get("ONI_MODEL", DEFAULT_MODEL))

    async def warm(self, request: TurnRequest) -> bool:
        """Start the process this session's next message will need, so that message need not wait for it. No model call: the
        process waits like one that has answered, under the same limits, and only a turn can make it do anything."""
        thread = self.threads.get(request.thread_id)
        if thread is None or thread.kind != "space" or thread.engine != self.name or not thread.session_id or thread.id in self._live:
            return False
        lock = self._sessions.setdefault(thread.id, asyncio.Lock())
        if lock.locked():  # a turn is running, and will leave its own process behind
            return False

        async def nowhere(event: Event) -> None:
            return None

        async with lock:
            await self._live.take(thread.id, None)  # one of this session may still be ending
            options = self.build_options(TurnState(thread.id), nowhere, thread.session_id, self._model(request),
                                         cwd=request.cwd, space=request.space)
            self._live.keep(thread.id, LiveProcess(self._client_factory, options))
        return True

    def untaint(self, thread_id: str) -> int:
        """Mohit's Untaint click: clear the session's taint and release approvals that only taint caused."""
        self.threads.clear_taint(thread_id)
        if (state := self._states.get(thread_id)) is not None:
            state.tainted = False
            state.taint_reasons.clear()
        return self.approvals.release_taint(thread_id)

    async def _drive(
        self, prompt: str, options: ClaudeAgentOptions, state: TurnState, emit: Callable[[Event], Any], keep: bool
    ) -> None:
        """Run one message on the session's live process, or on a new one, and decide whether that process may stay."""
        thread_id, progress = state.thread_id, _Progress()
        process: LiveProcess | None = None
        try:
            async with self._sessions.setdefault(thread_id, asyncio.Lock()):
                try:
                    if (thread := self.threads.get(thread_id)) is not None:
                        for reason in thread.taint_reasons:  # again: the turn before may have ended only now
                            state.mark(reason)
                    process = await self._live.take(thread_id, options if keep else None)
                    if process is not None and not await self._answer(process, prompt, options, thread_id, progress, emit, True):
                        await process.close()  # it had died while it waited, and never got the message
                        process = None
                    if process is None:
                        process = LiveProcess(self._client_factory, options)
                        await self._answer(process, prompt, options, thread_id, progress, emit, False)
                    if not progress.ended:  # the CLI went away without a word: that is a failure, not an empty answer
                        await self._failed(thread_id, ENGINE, "Claude stopped before finishing", emit)
                except Exception as exc:  # engine/transport failure: surface it, never crash the server
                    log.exception("claude engine failed")
                    message = str(exc) or type(exc).__name__
                    if progress.handling:
                        await emit(Event("error", {"message": message, "kind": ENGINE}))
                    elif not progress.ended:  # after the result the turn's outcome is already known
                        kind = failure_kind(progress.error, getattr(exc, "api_error_status", None), message)
                        await self._failed(thread_id, kind, message, emit)
                finally:
                    if process is not None:
                        clean = progress.ended and not progress.failed and not process.spoiled and thread_id not in self._stopping
                        if keep and clean and not any(p.thread_id == thread_id for p in self.approvals.pending()):
                            self._live.keep(thread_id, process)
                        else:
                            await process.close()
        finally:
            await emit(_DONE)  # type: ignore[arg-type]

    async def _answer(self, process: LiveProcess, prompt: str, options: ClaudeAgentOptions, thread_id: str,
                      progress: _Progress, emit: Callable[[Event], Any], waited: bool) -> bool:
        """Ask the process and pass on what it says. False: it had waited, and was gone before it saw the message."""
        self._running[thread_id] = process
        heard = False
        try:
            async for msg in process.ask(prompt, options):
                heard = heard or not isinstance(msg, SystemMessage)
                progress.handling = True
                await self._translate(msg, thread_id, progress, emit, process)
                progress.handling = False
        except Exception:
            if heard or progress.handling or not waited:
                raise
            log.info("the live Claude process was gone; starting a new one", exc_info=True)
        return heard or not waited or thread_id in self._stopping

    async def close(self) -> None:
        """The server is going down: end the processes that wait for a next message."""
        await self._live.close()

    async def _failed(self, thread_id: str, kind: str, message: str, emit: Callable[[Event], Any]) -> None:
        """End a turn with an error event, after telling the outage monitor (so whoever sees the event sees the outage)."""
        if thread_id in self._stopping:
            await emit(Event("error", {"kind": "cancelled", "message": "stopped"}))
            return
        self._report(kind, message)
        await emit(Event("error", {
            "kind": kind if kind in (RATE_LIMIT, *OUTAGE_KINDS) else ENGINE,
            "message": message,
            "resets_at": self.usage.snapshot.resets_at if kind == RATE_LIMIT else None,
        }))

    def _report(self, kind: str | None, message: str = "") -> None:
        """Tell the outage monitor how Claude itself did (``None`` = it answered). A usage limit counts as an answer: it
        takes a working login to hit one. Best effort: bookkeeping never changes a turn."""
        if self.usage.outage is None:
            return
        try:
            if kind in OUTAGE_KINDS:
                self.usage.outage.failed(kind, message)
            elif kind in (None, RATE_LIMIT):
                self.usage.outage.succeeded()
        except Exception:
            log.exception("outage bookkeeping failed")

    async def _translate(
        self,
        msg: Any,
        thread_id: str,
        progress: _Progress,
        emit: Callable[[Event], Any],
        process: LiveProcess,
    ) -> None:
        """Turn one SDK message into zero or more events."""
        if isinstance(msg, StreamEvent):
            if msg.parent_tool_use_id is None:  # a subagent's half-written words are not the reply
                await self._partial(msg.event, progress, emit)
            return

        if isinstance(msg, SystemMessage):
            if msg.subtype == "init":
                source = (msg.data or {}).get("apiKeySource")
                if source not in (None, "none"):
                    # An API key won over the subscription login: this would bill the Console.
                    await emit(Event("error", {
                        "kind": "billing",
                        "message": f"Engine is authenticated via {source}, not the claude.ai "
                                   "subscription. Stopping to avoid pay-per-token billing.",
                    }))
                    process.spoiled = True
                    await process.client.interrupt()
            return

        if isinstance(msg, RateLimitEvent):
            snap = self.usage.update(msg.rate_limit_info.raw)
            await emit(Event("usage", {
                "five_hour": snap.five_hour, "seven_day": snap.seven_day,
                "status": snap.status, "resets_at": snap.resets_at,
            }))
            return

        if isinstance(msg, AssistantMessage):
            agent = msg.parent_tool_use_id
            if agent is None:  # a subagent's error is the main agent's to deal with, not the end of the turn
                progress.error = msg.error
                progress.error_text = "\n".join(b.text for b in msg.content if isinstance(b, TextBlock)) if msg.error else ""
            if agent is None and msg.usage:
                # The prompt size of the main agent's latest call is the session's context size (rollover check).
                u = msg.usage
                size = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                if size:
                    self.threads.set_context_tokens(thread_id, size)
            for block in msg.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    if msg.error:  # the CLI reporting a problem, not something Oni said
                        continue
                    if agent is None:
                        progress.say(block.text)
                    await emit(Event("text", {"text": block.text, "agent": agent}))
                elif isinstance(block, ThinkingBlock) and block.thinking.strip():
                    await emit(Event("thinking", {"text": block.thinking, "agent": agent}))
                elif isinstance(block, ToolUseBlock):
                    if (action := action_for(block.name, block.input)) is not None:
                        self._phone_pending[block.id] = action
                    self._calls[block.id] = (block.name, block.input, agent)
                    if agent is None:
                        progress.calls.add(block.name)
                    await emit(Event("tool_use", {
                        "id": block.id, "name": block.name, "input": block.input, "agent": agent,
                    }))
            return

        if isinstance(msg, UserMessage) and isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, ToolResultBlock):
                    if (action := self._phone_pending.pop(block.tool_use_id, None)) and not block.is_error:
                        await emit(Event("phone_action", action))
                    await emit(Event("tool_result", {
                        "id": block.tool_use_id,
                        "ok": not block.is_error,
                        "preview": _preview(block.content),
                    }))
                    name, tool_input, agent = self._calls.pop(block.tool_use_id, ("", None, None))
                    if name and not block.is_error and (touch := vault_touch(name, tool_input, result_text(block.content), self.settings.vault_dir)):
                        await emit(Event("vault_touch", {**touch, "agent": agent}))
            return

        if isinstance(msg, ResultMessage):
            progress.ended = True
            failed = progress.failed = msg.is_error or progress.error is not None
            final = msg.result if failed and msg.result else progress.reply(msg.result)
            self.threads.set_session(thread_id, self.name, msg.session_id)
            if final and not failed:  # an error's text ("limit reached") is not part of the conversation
                req = self._requests.get(thread_id)
                self.threads.append(thread_id, "assistant", final, engine=self.name,
                                    channel=req.channel if req else None, turn_id=req.turn_id if req else None,
                                    reply_to=req.user_message_id if req else None)
            if failed:
                said = msg.result if msg.is_error else None  # without the flag the result is Oni's own answer
                message = said or "; ".join(msg.errors or []) or progress.error_text or "the engine reported an error"
                if msg.subtype == "error_max_turns":  # Claude worked fine, for too long
                    self._report(None)
                await self._failed(thread_id, failure_kind(progress.error, msg.api_error_status, message, msg.subtype), message, emit)
            elif thread_id not in self._stopping:
                self._report(None)
            await emit(Event("result", {
                "text": final, "session_id": msg.session_id, "is_error": failed,
                "cost_usd": msg.total_cost_usd,  # the session's running total; TraceStore works out the turn's share
                "turns": msg.num_turns,
            }))

    @staticmethod
    async def _partial(raw: dict[str, Any], progress: _Progress, emit: Callable[[Event], Any]) -> None:
        """One raw streaming event: the next words, or the first sign of what comes next. Display only."""
        kind, block = raw.get("type"), raw.get("content_block") or {}
        if kind == "content_block_delta" and (raw.get("delta") or {}).get("type") == "text_delta":
            await emit(Event("text_delta", {"text": raw["delta"].get("text", ""), "agent": None}))
            progress.doing = None
            return
        if kind == "message_start" or (kind == "content_block_start" and block.get("type") == "thinking"):
            doing = ("thinking", None)
        elif kind == "content_block_start" and block.get("type") == "tool_use":
            doing = ("tool", block.get("name"))
        else:
            return
        if doing != progress.doing:
            progress.doing = doing
            await emit(Event("doing", {"what": doing[0], "tool": doing[1]}))

    async def stop(self, thread_id: str) -> bool:
        """Interrupt a running turn and deny any approval it is waiting on."""
        process = self._running.get(thread_id)
        client = process.client if process else None  # None while it is still starting
        if process is not None and client is not None:
            process.spoiled = True  # an interrupted conversation does not go on in the same process
            self._stopping.add(thread_id)  # before denying: the turn can end while the interrupt is on its way
        self.approvals.deny_all(thread_id)
        if client is None:
            return False
        await client.interrupt()
        return True

"""Claude engine: the Agent SDK on the claude.ai subscription.

Responsibilities:
- build isolated :class:`ClaudeAgentOptions` (no inherited plugins/MCP servers/settings,
  billing keys stripped, oni-tools mounted over HTTP, a ``researcher`` quarantine subagent);
- keep a Space's process alive between its messages (:mod:`oni.engine.live`);
- put the shared gate (:mod:`oni.engine.gate`) behind the SDK's hooks and ``can_use_tool``;
- translate SDK messages into Oni :class:`~oni.events.Event` objects;
- keep the Thread's transcript and ``session_id`` current so turns resume cheaply and a
  lost session or an engine switch can be rebuilt from Oni's own transcript;
- say what kind of failure a failed turn was, and report whether Claude itself works to the
  outage monitor (:mod:`oni.outage`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncGenerator, Callable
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

from oni import choice, lessons
from oni.activity import result_text, vault_touch, worked
from oni.approvals import ApprovalBroker
from oni.config import QUICK_START, Settings, engine_env, get_settings
from oni.engine import research, sandbox, second_wind
from oni.engine.base import NEW, STOPPED, TurnRequest, follow, record_user, take_carryover
from oni.engine.gate import Gate
from oni.engine.live import LiveProcess, LiveProcesses
from oni.engine.record import TurnRecord, close_books
from oni.events import Event
from oni.outage import ENGINE, OUTAGE_KINDS, RATE_LIMIT, failure_kind
from oni.phone import action_for
from oni.policy import ONI_PREFIX, RESEARCH_TOOLS, TurnState
from oni.protected import places
from oni.threads import ThreadStore
from oni.token_log import claude_use
from oni.tools.stage_tools import chat_is_done
from oni.trusted import TrustedLedger
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

# The built-in tools Oni uses. The rest of Claude Code's set only costs tokens, and AskUserQuestion shows a card Mohit
# never sees. The web tools are here for the researcher subagent; the hook below keeps the main agent off them.
BUILTINS = ["Bash", "Read", "Write", "Edit", "Glob", "Grep", "Agent", "ToolSearch", "WebSearch", "WebFetch"]
CLI_ENV = QUICK_START | {
    "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",  # Claude Code's own skills: 2,400 tokens Oni has no use for
    "CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1",  # the only subagent is the researcher
    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",  # nothing may outlive its turn (see pre_tool_use)
}

FILING = "mcp__oni__vault_writeback"
RESEARCH_MODEL = choice.DEFAULT_MODEL
BACKGROUND_MODEL = "haiku"
MAX_TURNS = 40
MAX_MESSAGE = 64 * 1024 * 1024  # one message of the CLI: a picture or PDF that is read comes whole, and over the SDK's 1 MB the turn died
STOP_S = 5.0  # how long Claude may take to end a stopped turn by itself before its process is ended
# The CLI's own words when it never started a call: a tool that does not exist, or arguments that do not fit.
BACKSTAGE = f"{ONI_PREFIX}backstage"
_NEVER_STARTED = re.compile(r"\s*(?:<tool_use_error>)?\s*(?:InputValidationError|Error: No such tool available)")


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


class _Turn:
    """One running turn: everything that must not be mixed up with another turn of the same session."""

    def __init__(self, request: TurnRequest, state: TurnState) -> None:
        self.request, self.state = request, state
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.record = TurnRecord()
        self.progress = _Progress()
        self.process: LiveProcess | None = None  # the one that has the message, once it does
        self.task: asyncio.Task[None] | None = None
        self.ended: str | None = None  # how it is over: "" when Claude's session has all of it, otherwise what went wrong

    async def emit(self, event: Event) -> None:
        self.record.note(event)
        self.queue.put_nowait(event)


def _deny(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}


def _hidden() -> list[str]:
    """Rules for the CLI's own searches: a Grep through a folder must skip the keys in it, which the gate cannot see."""
    return [f"Read(/{path}{below})" for path in places().secret for below in ("", "/**")]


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
        shell_prefix: str | None = None,  # the evals' own sandbox, in place of Oni's: macOS allows only one
    ) -> None:
        self.threads = threads
        self.approvals = approvals
        self.usage = usage
        self.settings = settings or get_settings()
        self._client_factory = client_factory
        self.shell_prefix = shell_prefix
        self._turns: dict[str, _Turn] = {}  # thread id -> its running turn
        self._live = LiveProcesses()
        # Two turns of one session never use it at the same time, not even while the first one is only cleaning up.
        self._sessions: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._phone_pending: dict[str, dict[str, Any]] = {}  # tool_use id -> action, until its result arrives
        self._calls: dict[str, tuple[str, Any, Any]] = {}  # tool_use id -> (name, input, agent), until its result arrives

    # ------------------------------------------------------------------ options

    def build_options(
        self,
        state: TurnState,
        emit: Callable[[Event], Any],
        resume: str | None,
        model: str,
        effort: choice.Effort | None = None,
        cwd: str | None = None,
        space: str | None = None,
        watched: bool = True,
        began: float | None = None,
    ) -> ClaudeAgentOptions:
        """Isolated options for one turn. Pure apart from reading prompt files and the lessons of when the session ``began``."""
        scratch = Path(cwd) if cwd else self.settings.data_dir / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        state.cwd = str(scratch.resolve())
        gate = Gate(state, self.approvals, self.threads, emit, TrustedLedger(self.settings.vault_dir))

        pace = research.Pace()

        async def pre_tool_use(input_data, tool_use_id, context):
            tool, tool_input = input_data.get("tool_name", ""), input_data.get("tool_input") or {}
            state.cwd = input_data.get("cwd") or state.cwd  # a `cd` in the shell moves it
            # What can never run is refused here too: the CLI lets some tools and commands run without asking can_use_tool.
            why = gate.refuses(tool, tool_input, input_data.get("agent_id"))
            # A turn ends when the main agent stops talking, and a background subagent's result would arrive after
            # that with nowhere to go (a scheduled weather text and a Lisbon-trip board task both stopped at "I'll
            # do it once the researcher reports back"). Subagents must run in the foreground so the turn waits.
            if not why and tool in ("Agent", "Task") and tool_input.get("run_in_background"):
                why = "Do not run subagents in the background: call it again without run_in_background and wait for its result in this turn."
            if tool in ("Agent", "Task"):
                pace.brief(str(tool_input.get("prompt") or ""))
            if not why and input_data.get("agent_id") and tool in RESEARCH_TOOLS:
                why = pace.over(input_data["agent_id"])
            if not why and tool == "WebFetch":
                why = lessons.refuses(self.settings.data_dir, tool_input.get("url"))
            if not why:
                # The CLI runs some calls without its permission callback; force it to ask where our policy requires it.
                asks = gate.would_ask(tool, tool_input)
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}} if asks else {}
            state.never_ran.add(tool_use_id or "")
            return _deny(why)

        def advice(event: str, tool: str, output: Any, agent: str | None = None) -> dict[str, Any]:
            hint = sandbox.hint(str(output)) if tool == "Bash" else None
            if tool in ("Agent", "Task") and research.declined(str(output)):
                hint = research.ASK_ANOTHER
            elif agent:
                hint = pace.remind(agent)
            return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": hint}} if hint else {}

        async def post_tool_use(input_data, tool_use_id, context):
            tool, response = input_data.get("tool_name", ""), input_data.get("tool_response")
            await gate.after(tool, input_data.get("tool_input"), response, input_data.get("agent_id"))
            return advice("PostToolUse", tool, response, input_data.get("agent_id"))

        async def post_tool_use_failure(input_data, tool_use_id, context):
            tool, error = input_data.get("tool_name", ""), str(input_data.get("error") or "")
            if (tool_use_id or "") in state.never_ran or _NEVER_STARTED.match(error):
                return {}
            await gate.after(tool, input_data.get("tool_input"), error, input_data.get("agent_id"), ok=False)
            return advice("PostToolUseFailure", tool, error, input_data.get("agent_id"))

        async def stop(input_data, tool_use_id, context):
            more = second_wind.nudge(state, str(input_data.get("last_assistant_message") or ""))
            return {"decision": "block", "reason": more} if more else {}

        async def can_use_tool(tool_name, tool_input, ctx):
            ruling = await gate.before(tool_name, tool_input, ctx.agent_id, call=ctx.tool_use_id)
            if not ruling.allowed:
                state.never_ran.add(ctx.tool_use_id or "")
                return PermissionResultDeny(message=ruling.message)
            if tool_name == BACKSTAGE:  # whose browser window the job goes on in
                state.used_stage = True
                return PermissionResultAllow(updated_input={**(ruling.input or tool_input), "chat": state.thread_id})
            return PermissionResultAllow(updated_input=ruling.input)

        headers = {"X-Oni-Space": space} if space else {}
        if state.allowlist is not None:  # without ToolSearch every schema is sent, so offer only what the job may call
            headers["X-Oni-Tools"] = ",".join(state.allowlist) or "none"
        oni_tools: McpHttpServerConfig = {"type": "http", "url": self.settings.tools_url, "headers": headers}
        return ClaudeAgentOptions(
            model=model,
            effort=effort,
            system_prompt=_prompt("main.md") + ("" if state.allowlist is not None else lessons.learned(self.settings.data_dir, self.settings.vault_dir, began)),
            permission_mode="default",
            # An allowlisted (read-only) job gets NO built-in tools at all: the CLI auto-approves some read-only
            # shell commands without ever calling can_use_tool, so a callback-only denial would leak.
            tools=[] if state.allowlist is not None else BUILTINS,
            can_use_tool=can_use_tool,
            # Session-only Claude Code schedulers silently lose the task (a 1:00am call never ran); use schedule_task.
            disallowed_tools=["CronCreate", "CronDelete", "CronList", "ScheduleWakeup", "RemoteTrigger", *_hidden()],
            hooks={
                "PreToolUse": [HookMatcher(hooks=[pre_tool_use])],
                "PostToolUse": [HookMatcher(hooks=[post_tool_use])],
                "PostToolUseFailure": [HookMatcher(hooks=[post_tool_use_failure])],
                "Stop": [HookMatcher(hooks=[stop])],
            },
            # The Space header lets oni-tools file media under that Space's Oni/media/ (it resolves the
            # folder from its own registry; no path travels in the header).
            mcp_servers={"oni": oni_tools},
            strict_mcp_config=True,  # ignore plugin / claude.ai / user MCP servers
            setting_sources=[],  # ignore ~/.claude settings, hooks, skills, CLAUDE.md
            agents={
                "researcher": AgentDefinition(
                    description=(
                        "Searches the web and reads pages, pictures and PDFs there in isolation, then reports the "
                        "facts with their links. Use for ANY internet lookup."
                    ),
                    prompt=research.instructions(),
                    tools=list(RESEARCH_TOOLS),
                    mcpServers=[research.web_server(self.settings.tools_url)],
                    model=RESEARCH_MODEL,
                    effort=choice.DEFAULT_EFFORT,
                    background=False,  # the turn must wait for the answer (see pre_tool_use)
                )
            },
            resume=resume,
            max_turns=MAX_TURNS,
            max_buffer_size=MAX_MESSAGE,
            cwd=str(scratch),
            env=engine_env() | CLI_ENV | self._shell_env(),
            include_partial_messages=watched,  # nobody watches a background job write
        )

    def _shell_env(self) -> dict[str, str]:
        """How the CLI starts its shell commands: through the sandbox. Without one the gate refuses every command."""
        if self.shell_prefix is None and sandbox.missing():
            return {}
        return {"CLAUDE_CODE_SHELL_PREFIX": self.shell_prefix or sandbox.install(), "SHELL": sandbox.SHELL}

    # ------------------------------------------------------------------ turns

    async def run_turn(self, request: TurnRequest) -> AsyncGenerator[Event]:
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
        if carry := take_carryover(self.threads, thread, request):
            prompt = carry + prompt
        record_user(self.threads, thread.id, request)

        state = TurnState(thread.id, pre_approved=request.pre_approved, allowlist=request.allowlist, outside=bool(thread.outside))
        for reason in thread.taint_reasons:  # the session's taint carries into every turn until rollover/Untaint
            state.mark(reason)
        turn = _Turn(request, state)
        self._turns[thread.id] = turn
        model, effort = self._model(request)
        options = self.build_options(state, turn.emit, resume, model, effort=effort, cwd=request.cwd, space=request.space,
                                     watched=not request.background, began=thread.created_at)
        await turn.emit(Event("turn_started", {"thread_id": thread.id, "engine": self.name, "model": model, "effort": effort}))
        # Only a conversation has a next message worth waiting for. A task with sends approved in advance, or a job, gets a
        # process of its own that ends with it.
        keep = thread.kind == "space" and not request.background and not request.pre_approved and request.allowlist is None
        turn.task = asyncio.create_task(self._drive(turn, prompt, options, keep))  # before the first event is out: Stop needs it
        try:
            async with contextlib.aclosing(follow(turn.task, turn.queue, lambda: state.stopped)) as events:
                async for event in events:
                    yield event
        finally:
            close_books(self.threads, request, turn.record, turn.ended, state.stopped)
            # Clean up only what is still THIS turn's: the next turn on the same session may already have started
            # (its caller sees our ``result`` event before this generator finishes), and must keep its state.
            if self._turns.get(thread.id) is turn:
                self.approvals.deny_all(thread.id)
                self._turns.pop(thread.id, None)

    def _model(self, request: TurnRequest) -> tuple[str, choice.Effort | None]:
        """The model and effort of a turn. Read for every turn, so a new choice counts from the next message."""
        if request.background:
            return request.model or BACKGROUND_MODEL, None
        chosen = choice.load(self.settings.data_dir)
        return choice.full_name(request.model) if request.model else chosen.model, chosen.effort

    async def warm(self, request: TurnRequest) -> bool:
        """Start the process the next message will need, so that message need not wait for it. ``request.thread_id`` is
        :data:`~oni.engine.base.NEW` for a session that does not exist yet. No model call: the process waits like one that
        has answered, under the same limits, and only a turn can make it do anything."""
        thread = self.threads.get(request.thread_id) if request.thread_id != NEW else None
        if request.thread_id != NEW and (thread is None or thread.kind != "space" or thread.engine != self.name):
            return False
        if thread is None or not thread.session_id:
            options = self._waiting_options(request, NEW, None)
            if self._live.ready_for_new(options):
                return False
            self._live.keep(NEW, LiveProcess(self._client_factory, options))
            return True
        if thread.id in self._live:
            return False
        lock = self._sessions.setdefault(thread.id, asyncio.Lock())
        if lock.locked():  # a turn is running, and will leave its own process behind
            return False
        async with lock:
            await self._live.take(thread.id, None)  # one of this session may still be ending
            self._live.keep(thread.id, LiveProcess(self._client_factory, self._waiting_options(request, thread.id, thread.session_id)))
        return True

    def _waiting_options(self, request: TurnRequest, thread_id: str, resume: str | None) -> ClaudeAgentOptions:
        """What a turn like this one would start its process with. Its gate is never asked: a turn brings its own."""
        async def nowhere(event: Event) -> None:
            return None

        thread = self.threads.get(thread_id) if resume else None
        began = thread.created_at if thread else None
        model, effort = self._model(request)
        return self.build_options(TurnState(thread_id), nowhere, resume, model, effort=effort, cwd=request.cwd, space=request.space, began=began)

    def untaint(self, thread_id: str) -> int:
        """Mohit's Untaint click: clear the session's taint and release approvals that only taint caused."""
        self.threads.clear_taint(thread_id)
        if (turn := self._turns.get(thread_id)) is not None:
            turn.state.tainted = False
            turn.state.taint_reasons.clear()
        return self.approvals.release_taint(thread_id)

    async def _drive(self, turn: _Turn, prompt: str, options: ClaudeAgentOptions, keep: bool) -> None:
        """Run one message on the session's live process, or on a new one, and decide whether that process may stay."""
        thread_id, progress, state = turn.state.thread_id, turn.progress, turn.state
        process: LiveProcess | None = None
        try:
            async with self._sessions.setdefault(thread_id, asyncio.Lock()):
                try:
                    if (thread := self.threads.get(thread_id)) is not None:
                        for reason in thread.taint_reasons:  # again: the turn before may have ended only now
                            state.mark(reason)
                    process = await self._live.take(thread_id, options if keep else None)
                    if process is not None and not await self._answer(turn, process, prompt, options, True):
                        await process.close()  # it had died while it waited, and never got the message
                        process = None
                    if process is None:
                        process = LiveProcess(self._client_factory, options)
                        await self._answer(turn, process, prompt, options, False)
                    if not progress.ended:  # the CLI went away without a word: that is a failure, not an empty answer
                        await self._failed(turn, ENGINE, "Claude stopped before finishing")
                except Exception as exc:  # engine/transport failure: surface it, never crash the server
                    log.exception("claude engine failed")
                    message = str(exc) or type(exc).__name__
                    if progress.handling:
                        await self._failed(turn, ENGINE, message, claude=False)
                    elif not progress.ended:  # after the result the turn's outcome is already known
                        await self._failed(turn, failure_kind(progress.error, getattr(exc, "api_error_status", None), message), message)
                finally:
                    if state.used_stage:
                        await chat_is_done(thread_id)
                    if process is not None:
                        clean = progress.ended and not progress.failed and not process.spoiled and not state.stopped
                        if keep and clean and not any(p.thread_id == thread_id for p in self.approvals.pending()):
                            self._live.keep(thread_id, process)
                        else:
                            await process.close()
        except asyncio.CancelledError:
            if not state.stopped:  # the server goes down
                raise
            if not progress.ended:
                await self._failed(turn, ENGINE, "stopped")

    async def _answer(self, turn: _Turn, process: LiveProcess, prompt: str, options: ClaudeAgentOptions, waited: bool) -> bool:
        """Ask the process and pass on what it says. False: it had waited, and was gone before it saw the message."""
        turn.process, progress = process, turn.progress
        heard = False
        try:
            async for msg in process.ask(prompt, options):
                heard = heard or not isinstance(msg, SystemMessage)
                progress.handling = True
                await self._translate(msg, turn, process)
                progress.handling = False
        except Exception:
            if heard or progress.handling or not waited:
                raise
            log.info("the live Claude process was gone; starting a new one", exc_info=True)
        return heard or not waited or turn.state.stopped

    async def close(self) -> None:
        """The server is going down: end the processes that wait for a next message."""
        await self._live.close()

    async def _failed(self, turn: _Turn, kind: str, message: str, claude: bool = True) -> None:
        """End a turn with an error event, after telling the outage monitor (so whoever sees the event sees the outage).
        ``claude``: the failure is Claude's, not Oni's own."""
        await self.approvals.withdraw_all(turn.state.thread_id, turn.emit)
        if turn.ended is None:
            turn.ended = "Mohit stopped it" if turn.state.stopped else f"Claude failed ({message[:200]})"
        if turn.state.stopped:
            await turn.emit(Event("error", dict(STOPPED)))
            return
        if claude:
            self._report(kind, message)
        await turn.emit(Event("error", {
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

    async def _translate(self, msg: Any, turn: _Turn, process: LiveProcess) -> None:
        """Turn one SDK message into zero or more events."""
        progress, emit, thread_id = turn.progress, turn.emit, turn.state.thread_id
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
            try:
                snap = self.usage.update(msg.rate_limit_info.raw)
            except Exception:  # bookkeeping never ends a turn
                log.exception("could not read Claude's limits")
                return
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
                self._context(thread_id, msg.usage)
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
                    never = block.tool_use_id in turn.state.never_ran or (block.is_error and _NEVER_STARTED.match(result_text(block.content)))
                    name, tool_input, agent = self._calls.pop(block.tool_use_id, ("", None, None))
                    await emit(Event("tool_result", {
                        "id": block.tool_use_id,
                        "ok": worked(name, not block.is_error, result_text(block.content)),
                        "ran": not never,
                        "preview": _preview(block.content),
                    }))
                    if name and not block.is_error and (touch := vault_touch(name, tool_input, result_text(block.content), self.settings.vault_dir)):
                        await emit(Event("vault_touch", {**touch, "agent": agent}))
            return

        if isinstance(msg, ResultMessage):
            progress.ended = True
            failed = progress.failed = msg.is_error or progress.error is not None
            final = msg.result if failed and msg.result else progress.reply(msg.result)
            turn.ended = ""
            self.threads.set_session(thread_id, self.name, msg.session_id)
            if final and not failed:  # an error's text ("limit reached") is not part of the conversation
                req = turn.request
                self.threads.append(thread_id, "assistant", final, engine=self.name,
                                    channel=req.channel, turn_id=req.turn_id, reply_to=req.user_message_id)
            if failed:
                said = msg.result if msg.is_error else None  # without the flag the result is Oni's own answer
                message = said or "; ".join(msg.errors or []) or progress.error_text or "the engine reported an error"
                if msg.subtype == "error_max_turns":  # Claude worked fine, for too long
                    self._report(None)
                await self._failed(turn, failure_kind(progress.error, msg.api_error_status, message, msg.subtype), message)
            elif not turn.state.stopped:
                self._report(None)
            await emit(Event("result", {
                "text": final, "session_id": msg.session_id, "is_error": failed,
                "cost_usd": msg.total_cost_usd,  # the session's running total; TraceStore works out the turn's share
                "turns": msg.num_turns,
                "tokens": claude_use(msg.model_usage, msg.usage, resumed=process.session_id is not None),
            }))

    def _context(self, thread_id: str, usage: dict[str, Any]) -> None:
        """The prompt size of the main agent's latest call is the session's context size (rollover check)."""
        try:
            if size := sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")):
                self.threads.set_context_tokens(thread_id, size)
        except Exception:  # bookkeeping never ends a turn
            log.exception("could not note the session's size")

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
        """End the running turn, whatever it is doing: waiting for the session or for the CLI to start, thinking, running a
        tool, or waiting for Mohit."""
        turn = self._turns.get(thread_id)
        if turn is None or turn.ended is not None:
            self.approvals.deny_all(thread_id)
            return False
        first, turn.state.stopped = not turn.state.stopped, True  # before denying: a denied call goes on at once
        self.approvals.deny_all(thread_id)
        if not first or turn.task is None:  # a second press must not cut the cleaning up short
            return True
        process = turn.process
        if process is None or not process.asking:  # Claude has not seen the message, and never will
            turn.task.cancel()
            return True
        process.spoiled = True  # an interrupted conversation does not go on in the same process
        # Interrupted, Claude writes a proper end into its session. If it does not do so soon, its process is ended.
        late = asyncio.get_running_loop().call_later(STOP_S, turn.task.cancel)
        turn.task.add_done_callback(lambda _: late.cancel())
        try:
            await asyncio.wait_for(process.client.interrupt(), STOP_S)
        except Exception:
            log.warning("could not interrupt Claude; ending its process", exc_info=True)
            turn.task.cancel()
        return True

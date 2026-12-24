"""The thinking Stage asks Oni for: what to press next, is it done, what does the screen say.

Stage used to call the Claude and TypeSafe APIs with keys of its own. Now it asks here, and Mohit's plans answer, like for
everything else Oni does. Stage asks once per screen, so a question must not be slower than an API call was. What makes
that true, measured on 24 Dec 2026 with Haiku on Stage's own questions (median; the API took 1.11 s):

- A process started for the question: 1.5 s. Most of the loss is the first connection it makes.
- A process that has answered before: 0.88 to 1.04 s, also after 45 s of rest.
- The answer is there 0.2 to 0.3 s before the process says that it is finished, so nobody waits for that.
- Haiku thinks first unless the request itself says it must not: 2 to 4 s for a question the API answered in 1 s.
- The CLI adds a note about folders and shells after the question. Without it Haiku chose right on 21 of 27 screens that
  need counting, with it on 13. (The API: 16 of 18. With the ``count`` that Stage's pilot asks for: 27 of 27.)

So processes are kept. **Nothing may be carried from one question to the next**: a kept process is wiped (``/clear``, 9 ms)
before anybody else gets it, and one that could not be wiped is ended. They hold no tools, no settings and no MCP servers,
and write no transcript: the questions are full of what is on Mohit's screen. A *talk* (one iPhone job) is the exception: its
questions belong together, so its process is its own and ends with it.

When Claude is at its limit or signed out, Codex answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    RateLimitEvent,
    ResultMessage,
    TextBlock,
)
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from oni.config import QUICK_START, Settings, engine_env
from oni.engine.app_server import AppServer, CodexError, Launch
from oni.engine.live import LiveProcess
from oni.local_only import LOCAL
from oni.outage import ENGINE, LOGIN, OUTAGE_KINDS, RATE_LIMIT, failure_kind
from oni.token_log import TokenLog, claude_use, codex_use
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

QUICK, CAREFUL = "claude-haiku-5-5", "claude-sonnet-5-6"
MAX_IDLE = 4  # processes at rest, about 150 MB each; the one unused for longest goes first
FRESH_S = 60.0  # a process that answered this recently still has its connection
TALK_S = 1800.0  # an iPhone job may wait for Mohit's yes
ANSWER_S = 120.0
CLEAR = "/clear"
ONLY_THE_QUESTION = {"CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO": "1", "CLAUDE_CODE_DISABLE_CURRENT_DATE": "1",
                     "CLAUDE_CODE_TOTAL_TOKENS_REMINDER": "false"}
# The SDK's own ``thinking: disabled`` does not reach Haiku 5.5 (CLI 2.1.356: it thought for 200 to 800 tokens all the same).
NO_THINKING = {"CLAUDE_CODE_EXTRA_BODY": json.dumps({"thinking": {"type": "disabled"}})}
ONE_OBJECT = ("\n\nAnswer with one JSON object on one line and nothing else: no code fence, no other words, no empty or needless fields. "
              "It must fit this schema:\n")
AGAIN = "That was not one JSON object that fits the schema. Answer again with only that object."
NO_TOOLS = "You have no tools and need none: everything you may use is in the message. Answer at once."


class Question(BaseModel):
    system: str
    user: str | list[dict[str, Any]] = Field(description="text, or text and image blocks as the Messages API takes them")
    answer: dict[str, Any] = Field(description="the JSON schema of the answer")
    careful: bool = False  # the better model, which thinks first
    effort: Literal["low", "medium", "high"] = "medium"  # of the better model
    talk: str | None = None  # questions with the same talk are one conversation
    first: bool = False  # this question opens its talk


class Failed(Exception):
    """No answer. ``kind`` is an Oni error kind (:mod:`oni.outage`)."""

    def __init__(self, message: str, kind: str = ENGINE) -> None:
        super().__init__(message)
        self.kind = kind


def one_object(text: str, schema: dict[str, Any]) -> dict[str, Any] | None:
    """The answer, if it is an object with everything the schema requires."""
    found = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        value = json.loads(found.group(0)) if found else None
    except ValueError:
        return None
    return value if isinstance(value, dict) and all(k in value for k in schema.get("required", ())) else None


class _Desk:
    """A process and what this module knows about it."""

    def __init__(self, process: LiveProcess, options: ClaudeAgentOptions) -> None:
        self.process, self.options = process, options
        self.id, self.used_at = uuid.uuid4().hex, 0.0
        self.ending: asyncio.Task[Any] | None = None  # an answer that was given already; the process is finishing its turn


class StageMind:
    def __init__(self, settings: Settings, usage: UsageTracker, tokens: TokenLog | None = None, *,
                 client: Callable[..., Any] = ClaudeSDKClient, launch: Launch | None = None) -> None:
        self.settings, self.usage, self.tokens = settings, usage, tokens
        self._client, self._launch = client, launch
        self._idle: list[tuple[str, _Desk]] = []  # (what it was started for, the process), the latest used last
        self._wiping: list[tuple[str, asyncio.Event]] = []  # (what it was started for, set when it is back or ended)
        self._talks: dict[str, _Desk] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._codex: AppServer | None = None
        self._codex_talks: dict[str, str] = {}  # talk -> Codex's thread
        self._codex_turn = asyncio.Lock()  # one app server answers one question at a time

    # ---- asking -------------------------------------------------------------------------------------------------

    async def ask(self, q: Question) -> dict[str, Any]:
        began = time.perf_counter()
        blocked = self.usage.claude_blocked()
        if q.talk in self._codex_talks or (blocked and self.usage.stand_in):
            answer, model = await self._ask_codex(q)
        else:
            try:
                answer, model = await self._ask_claude(q)
            except Failed as exc:
                if exc.kind not in (LOGIN, RATE_LIMIT) or not self.usage.stand_in or (q.talk and not q.first):
                    raise
                log.warning("Claude cannot answer Stage (%s); Codex takes over", exc.kind)
                answer, model = await self._ask_codex(q)
        return {"answer": answer, "model": model, "ms": round((time.perf_counter() - began) * 1000)}

    async def ready(self, q: Question) -> bool:
        """Get a process ready for a question like this one, so that the first question of a job is as quick as the next."""
        if self.usage.claude_blocked():
            return False
        key, options = self._options(q)
        if any(k == key and time.monotonic() - desk.used_at < FRESH_S for k, desk in self._idle):
            return False
        desk, clean = await self._get(key, options), False
        try:
            async with asyncio.timeout(ANSWER_S):
                await self._say(desk, "Nothing to do yet. Answer {}", {})
            clean = True
        finally:
            self._after(key, desk, clean)
        return True

    # ---- Claude -------------------------------------------------------------------------------------------------

    def _options(self, q: Question) -> tuple[str, ClaudeAgentOptions]:
        scratch = self.settings.data_dir / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        system = q.system + ONE_OBJECT + json.dumps(q.answer, separators=(",", ":"), ensure_ascii=False)
        how: dict[str, Any] = {"model": CAREFUL, "effort": q.effort} if q.careful else {"model": QUICK}
        options = ClaudeAgentOptions(
            system_prompt=system, tools=[], allowed_tools=[], mcp_servers={}, strict_mcp_config=True, setting_sources=[], max_turns=1,
            cwd=str(scratch), env=engine_env() | QUICK_START | ONLY_THE_QUESTION | ({} if q.careful else NO_THINKING),
            extra_args={"no-session-persistence": None}, **how)
        return json.dumps([how, system]), options

    def _start(self, options: ClaudeAgentOptions) -> _Desk:
        return _Desk(LiveProcess(self._client, options), options)

    async def _get(self, key: str, options: ClaudeAgentOptions) -> _Desk:
        """A process for this kind of question: one at rest, one that is just being wiped (9 ms, a new one takes 600), a new one."""
        if (desk := self._take(key)) is None:
            for wiping in [w for k, w in self._wiping if k == key]:
                await wiping.wait()
                if desk := self._take(key):
                    break
        return desk or self._start(options)

    def _take(self, key: str) -> _Desk | None:
        for i in reversed(range(len(self._idle))):
            if self._idle[i][0] == key:
                desk = self._idle.pop(i)[1]
                if desk.process.spoiled or desk.process.gone:
                    self._later(desk.process.close())
                    continue
                desk.process.rest(None)
                return desk
        return None

    async def _ask_claude(self, q: Question) -> tuple[dict[str, Any], str]:
        key, options = self._options(q)
        if q.talk and not q.first:
            if (desk := self._talks.pop(q.talk, None)) is None:
                raise Failed("Oni no longer has this conversation (it was restarted, or the job waited too long)")
            desk.process.rest(None)
        else:
            desk = await self._get(key, options)
        clean = False
        try:
            async with asyncio.timeout(ANSWER_S):
                answer = await self._say(desk, q.user, q.answer) or await self._say(desk, AGAIN, q.answer)
            clean = True
        except TimeoutError:
            raise Failed(f"Claude did not answer within {ANSWER_S:.0f} seconds") from None
        finally:
            if clean and q.talk:
                self._talks[q.talk] = desk
                desk.process.rest(lambda: self.end_talk(q.talk), TALK_S)
            else:
                self._after(key, desk, clean)
        if answer is None:
            raise Failed("the model gave no usable answer twice")
        return answer, str(options.model)

    async def _say(self, desk: _Desk, user: str | list[dict[str, Any]], schema: dict[str, Any]) -> dict[str, Any] | None:
        """Put one message to a process and return its answer as soon as it is complete (None: not what was asked for)."""
        if desk.ending:
            await desk.ending
        answer: asyncio.Future[dict[str, Any] | None] = asyncio.get_running_loop().create_future()

        def ready(said: dict[str, Any]) -> None:
            if not answer.done():
                answer.set_result(said)

        async def listen() -> None:
            try:
                text = await self._listen(desk, user, ready, schema)
            except Exception as exc:
                if answer.done():
                    raise
                answer.set_exception(exc)
            else:
                if not answer.done():
                    answer.set_result(one_object(text, schema))

        desk.ending = asyncio.create_task(listen())
        return await answer

    async def _listen(self, desk: _Desk, user: str | list[dict[str, Any]], ready: Callable[[dict[str, Any]], Any], schema: dict[str, Any]) -> str:
        """Hear a process out. ``ready`` gets the answer when it is complete; a problem after that ends the process."""
        texts: list[str] = []
        error, result = None, None
        try:
            async for msg in desk.process.ask(user if isinstance(user, str) else _message(user), desk.options):
                if isinstance(msg, RateLimitEvent):
                    self.usage.update(msg.rate_limit_info.raw)
                elif isinstance(msg, AssistantMessage):
                    error = msg.error
                    texts += [b.text for b in msg.content if isinstance(b, TextBlock)]
                    if not error and (answer := one_object("\n".join(texts), schema)) is not None:
                        ready(answer)
                elif isinstance(msg, ResultMessage):
                    result = msg
        except Exception as exc:
            raise self._failure(None, None, str(exc) or type(exc).__name__) from exc
        if result is None:
            raise self._failure(None, None, "Claude stopped without an answer")
        if self.tokens:
            self.tokens.add("stage", "claude", claude_use(result.model_usage, result.usage, resumed=False), session_id=desk.id)
        if result.is_error or error:
            message = result.result or "; ".join(result.errors or []) or "\n".join(texts) or "Claude reported an error"
            raise self._failure(error, result.api_error_status, message, result.subtype)
        if self.usage.outage is not None:
            self.usage.outage.succeeded()
        desk.used_at = time.monotonic()
        return "\n".join(texts) or result.result or ""

    def _failure(self, error: str | None, status: int | None, message: str, subtype: str = "success") -> Failed:
        kind = failure_kind(error, status, message, subtype)
        if kind in OUTAGE_KINDS and self.usage.outage is not None:
            self.usage.outage.failed(kind, message)
        return Failed(message, kind)

    def _after(self, key: str, desk: _Desk, clean: bool) -> None:
        """Wipe a process and put it back, without keeping whoever has the answer waiting."""
        if not clean:
            self._later(self._end(desk))
            return
        entry = (key, asyncio.Event())
        self._wiping.append(entry)

        async def wipe() -> None:
            try:
                await self._put_back(key, desk)
            finally:
                self._wiping.remove(entry)
                entry[1].set()

        self._later(wipe())

    async def _end(self, desk: _Desk) -> None:
        await desk.process.close()
        if desk.ending:  # it hears that the process is gone
            await asyncio.wait([desk.ending], timeout=5)
            desk.ending.cancel()

    async def _put_back(self, key: str, desk: _Desk) -> None:
        wiped = False
        try:
            async with asyncio.timeout(10):
                if desk.ending:
                    await desk.ending
                async for msg in desk.process.ask(CLEAR, desk.options):
                    wiped = isinstance(msg, ResultMessage) and not msg.is_error
        except Exception:
            log.warning("could not wipe a process that answered Stage", exc_info=True)
        if not wiped or desk.process.spoiled:
            await self._end(desk)
            return
        self._idle.append((key, desk))
        desk.process.rest(lambda: self._drop(desk))
        for _, oldest in self._idle[:-MAX_IDLE]:
            self._drop(oldest)

    def _drop(self, desk: _Desk) -> None:
        self._idle = [(k, d) for k, d in self._idle if d is not desk]
        self._later(desk.process.close())

    def end_talk(self, talk: str | None) -> None:
        self._codex_talks.pop(talk or "", None)
        if desk := self._talks.pop(talk or "", None):
            self._later(self._end(desk))

    # ---- Codex --------------------------------------------------------------------------------------------------

    async def _ask_codex(self, q: Question) -> tuple[dict[str, Any], str]:
        blocks: list[dict[str, Any]] = [{"type": "text", "text": q.user}] if isinstance(q.user, str) else q.user
        text = "\n\n".join(b["text"] for b in blocks if b.get("type") == "text")
        pictures = [f"data:{b['source']['media_type']};base64,{b['source']['data']}" for b in blocks if b.get("type") == "image"]
        try:
            async with self._codex_turn, asyncio.timeout(ANSWER_S):
                app = await self._codex_app()
                await app.check_plan(look=not self.usage.codex.plenty)
                thread = self._codex_talks.get(q.talk or "") or await app.thread({
                    "isolatedDynamicTools": True, "dynamicTools": [], "developerInstructions": NO_TOOLS,
                    "baseInstructions": q.system + ONE_OBJECT + json.dumps(q.answer, ensure_ascii=False)})
                answer = one_object(await self._codex_says(app, thread, text, pictures), q.answer)
                if answer is None:
                    answer = one_object(await self._codex_says(app, thread, AGAIN), q.answer)
                if self.tokens:
                    self.tokens.add("stage", "codex", codex_use([(app.model, app.tokens)]), session_id=thread)
        except (CodexError, TimeoutError) as exc:
            await self._end_codex()
            if isinstance(exc, TimeoutError):
                raise Failed(f"Codex did not answer within {ANSWER_S:.0f} seconds") from None
            if exc.kind != ENGINE:
                self.usage.codex.failed(exc.resets_at)
            raise Failed(f"Claude is not available, and Codex could not stand in: {exc}", exc.kind) from exc
        self.usage.codex.worked()
        if q.talk:
            self._codex_talks[q.talk] = thread
        if answer is None:
            raise Failed("the model gave no usable answer twice")
        return answer, app.model

    async def _codex_app(self) -> AppServer:
        """One app server for all questions: starting one takes seconds."""
        if self._codex is None or self._codex.gone:
            await self._end_codex()
            self._codex = await AppServer.start((), self.settings.data_dir / "scratch", self._launch)
            self._codex.on_limits = self.usage.codex.update
        return self._codex

    @staticmethod
    async def _codex_says(app: AppServer, thread: str, text: str, pictures: list[str] | None = None) -> str:
        said = ""
        async for method, body in app.turn(thread, text, {"userMessage", "agentMessage", "reasoning"}, effort="low", pictures=pictures or ()):
            item = body.get("item") or {}
            if method == "item/completed" and item.get("type") == "agentMessage":
                said = str(item.get("text") or "") or said
        return said

    async def _end_codex(self) -> None:
        app, self._codex = self._codex, None
        self._codex_talks.clear()
        if app is not None:
            await app.close()

    # ---- the end ------------------------------------------------------------------------------------------------

    def _later(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def settled(self) -> None:
        """Wait until every process that is being wiped or ended is."""
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def close(self) -> None:
        await self.settled()
        for desk in [*(d for _, d in self._idle), *self._talks.values()]:
            self._later(self._end(desk))
        self._idle.clear()
        self._talks.clear()
        with contextlib.suppress(Exception):
            await self._end_codex()
        await self.settled()


async def _message(content: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


def build_mind_router(mind: StageMind) -> APIRouter:
    api = APIRouter(dependencies=LOCAL)  # the questions hold what is on the screen

    @api.post("/stage/ask")
    async def ask(q: Question):
        try:
            return await mind.ask(q)
        except Failed as exc:
            return JSONResponse({"error": str(exc), "kind": exc.kind}, status_code=503)

    @api.post("/stage/ready")
    async def ready(q: Question):
        try:
            return {"started": await mind.ready(q)}
        except (Failed, TimeoutError):  # the question itself will say what is wrong
            return {"started": False}

    @api.delete("/stage/talks/{talk}")
    async def end(talk: str):
        mind.end_talk(talk)
        return {"ok": True}

    return api

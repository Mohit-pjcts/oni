"""A scripted stand-in for ClaudeSDKClient, so tests of the Claude engine need no network or API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any, ClassVar, Self

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

from oni.approvals import ApprovalBroker
from oni.engine.base import TurnRequest
from oni.engine.claude import ClaudeEngine
from oni.threads import ThreadStore
from oni.usage import UsageTracker

LOGIN_TEXT = "Failed to authenticate: OAuth session expired and could not be refreshed"  # the CLI's real words

Script = Callable[[Any, "FakeClient"], AsyncIterator[Any]]


def result(session_id: str = "sess-1", text: str = "ok", is_error: bool = False, **kw: Any) -> ResultMessage:
    return ResultMessage(
        subtype="success", duration_ms=1, duration_api_ms=1, is_error=is_error,
        num_turns=1, session_id=session_id, result=text, total_cost_usd=0.0, **kw,
    )


class FakeClient:
    """Async-context-manager client. ``script(options, client)`` yields the SDK messages;
    inside it the test may call ``options.hooks`` / ``options.can_use_tool`` like the CLI would. It runs once per
    message, and like the real process the client stays until it is closed or a script ends without a result."""

    last: FakeClient | None = None
    started: ClassVar[list[FakeClient]] = []  # every one so far, for tests that count processes

    def __init__(self, script: Script, options: Any) -> None:
        self.script = script
        self.options = options
        self.prompt: str | None = None
        self.prompts: list[str] = []
        self.interrupted = False
        self.closed = False
        self._asked: asyncio.Queue[str | None] = asyncio.Queue()
        FakeClient.last = self
        FakeClient.started.append(self)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.closed = True

    async def query(self, prompt: str) -> None:
        self.prompt = prompt
        self.prompts.append(prompt)
        self._asked.put_nowait(prompt)

    def die(self) -> None:
        """The process goes away while nobody is asking it anything."""
        self._asked.put_nowait(None)

    async def interrupt(self) -> None:
        self.interrupted = True

    async def receive_messages(self) -> AsyncIterator[Any]:
        ended = True
        while ended and await self._asked.get() is not None:
            ended = False
            async for message in self.script(self.options, self):
                yield message
                ended = ended or isinstance(message, ResultMessage)


def factory(script: Script) -> Callable[..., FakeClient]:
    return lambda options: FakeClient(script, options)


def make_engine(script, timeout_s=5):
    threads = ThreadStore()
    approvals = ApprovalBroker(timeout_s=timeout_s)
    engine = ClaudeEngine(threads, approvals, UsageTracker(), client_factory=factory(script))
    return engine, threads, approvals


async def collect(engine, thread_id, prompt="hi", **kw):
    return [e async for e in engine.run_turn(TurnRequest(thread_id, prompt, **kw))]


async def login_failure(options, client):
    yield AssistantMessage(content=[TextBlock(text=LOGIN_TEXT)], model="<synthetic>", error="authentication_failed")
    yield result(text=LOGIN_TEXT, is_error=True)

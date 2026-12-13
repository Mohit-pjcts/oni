"""A scripted stand-in for ClaudeSDKClient so engine tests need no network or API."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from claude_agent_sdk import ResultMessage

Script = Callable[[Any, "FakeClient"], AsyncIterator[Any]]


def result(session_id: str = "sess-1", text: str = "ok", is_error: bool = False, **kw: Any) -> ResultMessage:
    return ResultMessage(
        subtype="success", duration_ms=1, duration_api_ms=1, is_error=is_error,
        num_turns=1, session_id=session_id, result=text, total_cost_usd=0.0, **kw,
    )


class FakeClient:
    """Async-context-manager client. ``script(options, client)`` yields the SDK messages;
    inside it the test may call ``options.hooks`` / ``options.can_use_tool`` like the CLI would."""

    last: FakeClient | None = None

    def __init__(self, script: Script, options: Any) -> None:
        self.script = script
        self.options = options
        self.prompt: str | None = None
        self.interrupted = False
        FakeClient.last = self

    async def __aenter__(self) -> FakeClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def query(self, prompt: str) -> None:
        self.prompt = prompt

    async def interrupt(self) -> None:
        self.interrupted = True

    def receive_response(self) -> AsyncIterator[Any]:
        return self.script(self.options, self)


def factory(script: Script) -> Callable[..., FakeClient]:
    return lambda options: FakeClient(script, options)

"""One-shot model calls with no tools (Working Log summaries, the router's tie-breaker, the outage probe).

Runs Haiku through the Agent SDK on the subscription, like every other Oni call: no built-in tools,
no MCP servers, no inherited settings, billing keys stripped, one turn. ``kind`` says what the
call was for in the Cost tab. Callers check
``usage.should_defer_background()`` first when the call is background work.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    RateLimitEvent,
    ResultMessage,
    TextBlock,
    query,
)

from oni.config import QUICK_START, engine_env, get_settings
from oni.outage import ENGINE, failure_kind
from oni.token_log import TokenLog, claude_use
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

QUICK_MODEL = "haiku"
tokens: TokenLog | None = None  # set by the server: these calls take from the same limits as a turn
PROBE_TIMEOUT_S = 120.0  # with no network the CLI retries for minutes; that is an answer too


@dataclass
class Answer:
    text: str = ""
    failure: tuple[str, str] | None = None  # (kind, message) when Claude did not answer, see outage.failure_kind


async def call(system: str, prompt: str, model: str = QUICK_MODEL, kind: str = "other",
               usage: UsageTracker | None = None) -> Answer:
    """Ask ``prompt`` and report either the answer or what kind of failure it was. Never raises an engine error."""
    scratch = get_settings().data_dir / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    options = ClaudeAgentOptions(
        model=model, system_prompt=system, tools=[], allowed_tools=[], mcp_servers={},
        strict_mcp_config=True, setting_sources=[], max_turns=1, cwd=str(scratch), env=engine_env() | QUICK_START,
    )
    if kind == "mentions":
        options.extra_args = {"no-session-persistence": None}
        options.env = {**options.env, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
    texts: list[str] = []
    error: str | None = None
    result: ResultMessage | None = None
    try:
        async for msg in query(prompt=prompt, options=options):
            if isinstance(msg, RateLimitEvent) and usage is not None:
                usage.update(msg.rate_limit_info.raw)
            elif isinstance(msg, AssistantMessage):
                error = msg.error
                texts += [b.text for b in msg.content if isinstance(b, TextBlock)]
            elif isinstance(msg, ResultMessage):
                result = msg
    except Exception as exc:  # noqa: BLE001 - every engine error becomes a named failure
        if result is None:  # after an error result the CLI also exits non-zero, which says nothing new
            message = str(exc) or type(exc).__name__
            return Answer(failure=(failure_kind(None, None, message), message))
    if result is None:
        return Answer(failure=(ENGINE, "Claude stopped without an answer"))
    if tokens:
        tokens.add(kind, "claude", claude_use(result.model_usage, result.usage, resumed=False))
    if result.is_error or error:
        message = result.result or "; ".join(result.errors or []) or "\n".join(texts) or "the engine reported an error"
        return Answer(failure=(failure_kind(error, result.api_error_status, message, result.subtype), message))
    return Answer(text=(result.result or "\n".join(texts)).strip())


async def ask(system: str, prompt: str, model: str = QUICK_MODEL, kind: str = "other") -> str:
    """Return the model's text answer to ``prompt`` (empty string on an engine error)."""
    answer = await call(system, prompt, model, kind)
    if answer.failure:
        log.warning("quick call failed (%s): %s", *answer.failure)
    return answer.text


async def probe() -> tuple[str, str] | None:
    """The smallest possible check that Claude works again: None if it answered, else what failed."""
    try:
        return (await asyncio.wait_for(call("Reply with the single word: ok", "ok?", kind="check"), PROBE_TIMEOUT_S)).failure
    except TimeoutError:
        return ENGINE, f"Claude did not answer within {PROBE_TIMEOUT_S:.0f} s"


def parse_json(text: str) -> dict[str, Any] | None:
    """The first JSON object in a model answer (tolerates code fences and chatter)."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        value = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None

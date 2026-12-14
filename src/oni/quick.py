"""One-shot model calls with no tools (Working Log summaries, the router's tie-breaker).

Runs Haiku through the Agent SDK on the subscription, like every other Oni call: no built-in tools,
no MCP servers, no inherited settings, billing keys stripped, one turn. Callers check
``usage.should_defer_background()`` first when the call is background work.
"""

from __future__ import annotations

import json
import re
from typing import Any

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

from oni.config import engine_env, get_settings

QUICK_MODEL = "haiku"


async def ask(system: str, prompt: str, model: str = QUICK_MODEL) -> str:
    """Return the model's text answer to ``prompt`` (empty string on an engine error)."""
    scratch = get_settings().data_dir / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    options = ClaudeAgentOptions(
        model=model, system_prompt=system, tools=[], allowed_tools=[], mcp_servers={},
        strict_mcp_config=True, setting_sources=[], max_turns=1, cwd=str(scratch), env=engine_env(),
    )
    texts: list[str] = []
    final = ""
    async for msg in query(prompt=prompt, options=options):
        if isinstance(msg, AssistantMessage):
            texts += [b.text for b in msg.content if isinstance(b, TextBlock)]
        elif isinstance(msg, ResultMessage) and not msg.is_error:
            final = msg.result or ""
    return (final or "\n".join(texts)).strip()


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

"""Daily memory review: propose durable facts for Mohit to approve (never write them).

Security properties kept from v1 (memory_extraction.py's docstring), because they are load-bearing:

* **Source restriction.** Only Mohit's own typed messages (``role='user'`` in chat threads) reach the
  extractor. Never assistant text, tool results, emails, web summaries, or background threads
  (automations, briefs), whose prompts are Oni-generated.
* **Isolated extraction.** The extractor is a separate tool-less Haiku call built with only that text, so
  nothing an email or page said can reach it. It cannot act; it can only return candidate strings.
* **Cap.** At most :data:`MAX_PER_THREAD` candidates per thread per run, whatever the model returns.
* **Approval.** Candidates only enter the queue (:class:`oni.facts.FactQueue`); a click approves each.
* **Yields.** Runs on Haiku and defers when the subscription windows are busy (PLAN decision 16).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

from oni.config import Settings, engine_env, get_settings
from oni.facts import FactQueue
from oni.phone import strip_marker
from oni.threads import ThreadStore
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

MAX_PER_THREAD = 3
MAX_TEXT_CHARS = 12_000
EXTRACTOR_MODEL = "haiku"

SYSTEM = (
    "You extract durable facts about a person from their own messages to their assistant. You see ONLY "
    "their words, no assistant replies, no tool output. Return a JSON array of at most 3 short plain "
    "statements about the person themself that are worth remembering across future conversations: stated "
    "preferences, identity details, standing constraints on how to help them, commitments they made. Do NOT "
    "include one-off requests, questions, or facts about anything else. If there is nothing, return [].\n"
    "Output ONLY the JSON array of strings."
)

Extractor = Callable[[str], Awaitable[list[str]]]


async def haiku_extractor(text: str, settings: Settings | None = None) -> list[str]:
    """Run the isolated, tool-less extraction call on Haiku (subscription)."""
    settings = settings or get_settings()
    scratch = settings.data_dir / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    options = ClaudeAgentOptions(
        model=EXTRACTOR_MODEL, system_prompt=SYSTEM, tools=[], allowed_tools=[], max_turns=1,
        setting_sources=[], strict_mcp_config=True, env=engine_env(), cwd=str(scratch),
    )
    out: list[str] = []
    async for msg in query(prompt=f"Their messages:\n\n{text}", options=options):
        if isinstance(msg, AssistantMessage):
            out += [b.text for b in msg.content if isinstance(b, TextBlock)]
        elif isinstance(msg, ResultMessage) and msg.is_error:
            raise RuntimeError(msg.result or "extractor failed")
    return parse_facts("".join(out))


def parse_facts(raw: str) -> list[str]:
    """Pull the JSON array of strings out of the model's reply; anything malformed yields []."""
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    return [x.strip() for x in data if isinstance(x, str) and x.strip()][:MAX_PER_THREAD]


@dataclass
class ReviewReport:
    deferred: bool = False
    threads_scanned: int = 0
    proposed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class MemoryReviewer:
    def __init__(self, threads: ThreadStore, queue: FactQueue, usage: UsageTracker,
                 extractor: Extractor | None = None) -> None:
        self.threads, self.queue, self.usage = threads, queue, usage
        self.extractor = extractor or haiku_extractor

    async def run(self, force: bool = False) -> ReviewReport:
        report = ReviewReport()
        if not force and self.usage.should_defer_background():
            report.deferred = True
            return report
        for thread in self.threads.list(limit=1000):
            if thread.kind != "chat":
                continue
            mine = [m for m in self.threads.messages(thread.id) if m.role == "user"]
            seen = self.queue.cursor(thread.id)
            fresh = mine[seen:]
            if not fresh:
                continue
            report.threads_scanned += 1
            text = "\n\n".join(strip_marker(m.content) for m in fresh)[-MAX_TEXT_CHARS:]
            try:
                candidates = (await self.extractor(text))[:MAX_PER_THREAD]
            except Exception as exc:  # leave the cursor so the next run retries
                log.warning("memory review failed for %s: %s", thread.id, exc)
                report.errors.append(f"{thread.id}: {exc}")
                continue
            for c in candidates:
                if self.queue.propose(c, thread.id):
                    report.proposed.append(c)
            self.queue.set_cursor(thread.id, len(mine))
        return report

"""What stands in for the outside world: both engines, the limits of the plans, iMessage and the small Haiku calls."""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from demo.steps import Script, call_ids, events_of, fail, full, wire
from demo.turns import (
    APPROVAL,
    BACK,
    FAILS,
    JOB,
    LONG,
    OUT_OF_ROOM,
    QUIET,
    RICH,
    SCENES,
    SIGNED_OUT,
    SIGNED_OUT_HALFWAY,
    TEXT,
    WEB,
    drift,
)
from demo.world import DAY, HOUR


def demo_use(rng: random.Random, model: str = "claude-sonnet-demo", size: float = 1.0) -> dict[str, Any]:
    """What one turn used, for the Cost tab: mostly cached input, like a real session."""
    from oni.token_log import FIELDS, rough_weight

    use: dict[str, Any] = {"fresh": rng.randint(3, 40), "cache_read": int(rng.uniform(20_000, 70_000) * size),
                           "cache_write": int(rng.uniform(800, 9_000) * size), "output": int(rng.uniform(150, 1_400) * size)}
    use["weight"] = rough_weight(use) * (0.1 if "haiku" in model else 1.0)
    return {"models": {model: {f: use[f] for f in FIELDS}}}


class DemoEngine:
    """Plays scripts where Claude or Codex would run: same events, same transcript writes, real approvals and Stop."""

    def __init__(self, threads: Any, approvals: Any, usage: Any, settings: Any, speed: float = 1.0, signed_out: bool = False, name: str = "claude") -> None:
        self.name = name
        self.threads, self.approvals, self.usage, self.settings = threads, approvals, usage, settings
        self.speed, self.signed_out = max(speed, 0.01), signed_out
        self._ids = call_ids(random.Random(99))
        self._random = random.Random(41)
        self._playing: dict[str, asyncio.Task] = {}

    def pick(self, request: Any) -> Script:
        if self.name == "codex" and not self.usage.codex.ready:
            return Script([fail("Codex is at its usage limit.", "rate_limit")])
        if self.signed_out:
            return SIGNED_OUT
        prompt = request.prompt.lower()
        if prompt.startswith("demo:"):
            name = prompt.removeprefix("demo:")
            return drift() if name == "drift" else SCENES[name]
        if request.background:
            return JOB
        breaks = {"use up the limit": OUT_OF_ROOM, "sign claude out": SIGNED_OUT_HALFWAY} if self.name == "claude" else {"bring claude back": BACK}
        for words, script in (*(((phrase,), script) for phrase, script in breaks.items()), (("fail", "error"), FAILS), (("email",), APPROVAL), (("text ", "send", "message "), TEXT), (("look up", "search the web", "news", "weather"), WEB),
                              (("code", "table", "simulate"), RICH), (("long", "whole report"), LONG)):
            if any(w in prompt for w in words):
                return script
        return QUIET

    async def run_turn(self, request: Any) -> AsyncIterator[Any]:
        from oni.engine.base import record_user, take_carryover
        from oni.events import Event

        thread = self.threads.get(request.thread_id)
        if thread is None:
            yield Event("error", {"message": f"unknown thread {request.thread_id}", "kind": "client"})
            return
        take_carryover(self.threads, thread, request)
        record_user(self.threads, thread.id, request)
        yield Event("turn_started", {"thread_id": thread.id, "engine": self.name, "model": request.model or "sonnet"})
        queue: asyncio.Queue[Any] = asyncio.Queue()
        task = self._playing[thread.id] = asyncio.create_task(self._play(request, self.pick(request), queue.put))
        task.add_done_callback(lambda _: queue.put_nowait(None))
        try:
            while (event := await queue.get()) is not None:
                yield event
            if task.cancelled():
                yield Event("error", {"message": "Stopped.", "kind": "cancelled"})
        finally:
            task.cancel()
            self.approvals.deny_all(thread.id)
            if self._playing.get(thread.id) is task:
                del self._playing[thread.id]

    async def _play(self, request: Any, script: Script, emit: Any) -> None:
        from oni.activity import vault_touch
        from oni.events import Event

        async def wait(seconds: float) -> None:
            await asyncio.sleep(seconds / self.speed)

        async def doing(what: str, tool: str | None = None) -> None:
            if self.name == "claude":  # Codex says nothing before a step is there
                await emit(Event("doing", {"what": what, "tool": tool}))

        reply = script.reply
        for step in script.steps:
            d = step.data
            if step.kind == "back":
                self._claude_is(working=True)
                continue
            if step.kind != "taint" and not d.get("parent"):  # a helper's own steps are not announced
                await doing("thinking")
                await wait(0.3)
                if step.kind in ("call", "spawn", "ask", "hold"):
                    await doing("tool", full(d.get("name", "Agent")))
            if step.kind not in ("ask", "hold"):
                for gap, kind, data in events_of(Script([step]), self._ids):
                    await wait(gap)
                    if kind == "error":
                        data = {**data, "resets_at": self._blocked(data["kind"], data["message"])}
                    if kind == "taint":
                        self.threads.add_taint(request.thread_id, data["reason"])
                    await emit(Event(kind, data))
                if step.kind == "fail":
                    return
                if step.kind == "call" and d["ok"] and (touch := vault_touch(full(d["name"]), d["input"], d["output"], self.settings.vault_dir)):
                    await emit(Event("vault_touch", {**touch, "agent": d["parent"]}))
                continue
            cid, name = next(self._ids), full(d["name"])
            await wait(0.3)
            await emit(Event("tool_use", {"id": cid, "name": name, "input": d["input"], "agent": None}))
            if step.kind == "hold":
                await asyncio.Event().wait()  # until Stop
            approved = bool(await self.approvals.request(request.thread_id, name, d["input"], d["reason"], emit, taint_only=d["taint_only"]))
            await wait(0.6)
            await emit(Event("tool_result", {"id": cid, "ok": approved, "preview": wire(d["name"], d["output"] if approved else "Mohit declined this action.")}))
            if not approved:
                reply = script.declined
                break
        await doing("thinking")
        await wait(0.8)
        for bit in re.findall(r"\S+\s*|\s+", reply):  # word by word, at about the pace a model writes
            await wait(0.03)
            await emit(Event("text_delta", {"text": bit, "agent": None}))
        await emit(Event("text", {"text": reply, "agent": None}))
        self.threads.append(request.thread_id, "assistant", reply, engine=self.name, channel=request.channel, turn_id=request.turn_id, reply_to=request.user_message_id)
        self.threads.set_session(request.thread_id, self.name, f"demo-{request.thread_id}")
        self.threads.set_context_tokens(request.thread_id, 34_000)
        await emit(Event("result", {"text": reply, "session_id": None, "is_error": False, "cost_usd": 0.0, "turns": 1, "tokens": demo_use(self._random)}))

    def _blocked(self, kind: str, message: str) -> int | None:
        """Record a failure where the engine it stands for would. Returns when its limit resets."""
        if self.name == "codex":
            return self.usage.codex.resets_at()
        if kind == "rate_limit":
            self._claude_is(working=False)
            return self.usage.snapshot.resets_at
        if self.usage.outage:
            self.usage.outage.failed(kind, message)
        return None

    def _claude_is(self, working: bool) -> None:
        self.usage.update(claude_usage(0.34 if working else 1.0, 0.52, "allowed" if working else "rejected"))
        if working and self.usage.outage:
            self.usage.outage.succeeded()

    async def warm(self, request: Any) -> bool:
        return self.name == "claude" and request.thread_id not in self._playing

    def untaint(self, thread_id: str) -> int:
        self.threads.clear_taint(thread_id)
        return self.approvals.release_taint(thread_id)

    async def stop(self, thread_id: str) -> bool:
        self.approvals.deny_all(thread_id)
        task = self._playing.get(thread_id)
        return bool(task and task.cancel())


def claude_usage(five: float, seven: float, status: str = "allowed", now: float | None = None) -> dict[str, Any]:
    """A rate-limit record as Claude sends it."""
    return {"status": status, "resetsAt": int((now or time.time()) + 2 * HOUR), "unifiedWindows": {"five_hour": {"utilization": five}, "seven_day": {"utilization": seven}}}


def demo_limits(scenario: str) -> type:
    """A stand-in for :class:`oni.limits.Limits`: the Cost tab's shapes with invented numbers, no HTTP, no Codex logs."""
    from oni import limits

    class DemoLimits:
        def __init__(self, usage: Any, ledger: Any, cap_usd: float, *_: Any, **__: Any) -> None:
            self.usage, self.ledger, self.cap = usage, ledger, cap_usd

        async def read(self, fresh: bool = False) -> dict[str, Any]:
            now = time.time()
            pod = {"month": limits.current_month(), "spent": round(self.ledger.month_total("runpod"), 4), "cap": self.cap}
            out: dict[str, Any] = {"claude": limits.claude(self.usage.snapshot), "read_at": now}
            if scenario in ("empty", "error"):
                refused = scenario == "error"
                return {**out, "codex": {"error": "Codex hasn't recorded its limits yet: they appear after its first turn."},
                        "elevenlabs": {"error": "ElevenLabs refused the balance check (503)." if refused else "ELEVENLABS_API_KEY is not set in Oni's .env."},
                        "runpod": {**pod, "account_error": "RunPod refused the balance check (503)." if refused else "RUNPOD_API_KEY is not set in Oni's .env."}}
            return {**out, "codex": {"five_hour": {"used": 1.0 if scenario == "neither" else 0.12, "window_minutes": 300, "resets_at": now + 2.4 * HOUR}, "weekly": {"used": 0.74, "window_minutes": 10080, "resets_at": now + 3.1 * DAY},
                                     "credits": None, "seen_at": now - 5 * HOUR, "plan": "plus"},
                    "elevenlabs": {"used": 18_420, "limit": 40_000, "left": 21_580, "tier": "starter", "resets_at": now + 11 * DAY, "floor": 3000},
                    "runpod": {**pod, "balance": 13.27, "spend_per_hour": 0.0}}

    return DemoLimits


class DemoNotifier:
    """Says a phone message was sent and sends nothing."""

    configured = True

    def __init__(self, *_: Any, **__: Any) -> None:
        self.sent: list[str] = []

    def notify(self, text: str) -> str:
        self.sent.append(text)
        return "Notified Mohit."


async def quick(*_: Any, prompt: str = "", **__: Any) -> AsyncIterator[Any]:
    """Stands in for the SDK's ``query`` under ``oni.quick``: the router, Working Log and probes get an empty answer. Only a
    message about a choir gets one, the offer to make a Space."""
    if "choir" in prompt.lower():
        from claude_agent_sdk import ResultMessage

        offer = {"new_space": {"name": "Harbour Choir", "description": "Rehearsals, scores and concerts of the harbour choir."}}
        yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id="demo", result=json.dumps(offer))

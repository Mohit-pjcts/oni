"""Usage and limits for every provider Oni spends from, for the dashboard's Cost tab.

Oni runs on subscriptions, so the useful numbers are how much of each allowance is left, not API-price estimates:

- **Claude**: the 5-hour and 7-day window fractions the CLI reports with each turn (:mod:`oni.usage`).
- **Codex**: the same two windows for the ChatGPT plan. Codex tells Oni's engine with every turn, and it writes them into
  every session log of its own (``~/.codex/sessions/**/rollout-*.jsonl``, ``token_count`` events). The newer one counts.
- **ElevenLabs**: the Starter plan's monthly characters, from ``/v1/user/subscription``.
- **RunPod**: this month's spend in Oni's ledger against ``RUNPOD_MONTHLY_CAP_USD``, plus the account balance.

Each provider is read independently: one failing shows its own error and never blanks the others.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

from oni import voice
from oni.spend import Ledger, current_month
from oni.usage import CodexUsage, UsageSnapshot

CODEX_SESSIONS = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "sessions"
RUNPOD_GRAPHQL = "https://api.runpod.io/graphql"
CACHE_SECONDS = 60.0  # the remote reads (ElevenLabs, RunPod) are cached this long


def claude(snap: UsageSnapshot) -> dict[str, Any]:
    """The Claude subscription windows as last reported (they update whenever a turn runs)."""
    five_hour, seven_day = snap.current()
    return {"five_hour": five_hour, "seven_day": seven_day, "status": snap.status,
            "resets_at": snap.resets_at, "seen_at": snap.seen_at or None}


def _window(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw or raw.get("used_percent") is None:
        return None
    return {"used": float(raw["used_percent"]) / 100.0, "window_minutes": raw.get("window_minutes"),
            "resets_at": raw.get("resets_at")}


def codex(sessions: Path = CODEX_SESSIONS, files: int = 8) -> dict[str, Any]:
    """The newest rate-limit snapshot in Codex's session logs. Reads only the tail of the newest few files."""
    if not sessions.is_dir():
        return {"error": "No Codex sessions yet (~/.codex/sessions is missing)."}
    logs = sorted(sessions.glob("*/*/*/rollout-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:files]
    for path in logs:
        try:
            with path.open("rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 512_000))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if '"rate_limits"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            limits = (event.get("payload") or {}).get("rate_limits") or event.get("rate_limits")
            if not isinstance(limits, dict):
                continue
            credits = limits.get("credits") or {}
            return {"five_hour": _window(limits.get("primary")), "weekly": _window(limits.get("secondary")),
                    "credits": None if not credits.get("has_credits") else credits.get("balance"),
                    "seen_at": path.stat().st_mtime, "plan": limits.get("plan_type")}
    return {"error": "Codex hasn't recorded its limits yet: they appear after its first turn."}


def codex_now(usage: CodexUsage, sessions: Path = CODEX_SESSIONS) -> dict[str, Any]:
    """Whichever is newer: what Codex told Oni's own engine, or its session logs (Mohit's coding sessions)."""
    logged = codex(sessions)
    if usage.seen_at <= logged.get("seen_at", 0.0):
        return logged
    return {"five_hour": usage.five_hour, "weekly": usage.weekly, "credits": usage.credits, "seen_at": usage.seen_at, "plan": usage.plan}


async def elevenlabs(transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """Characters used and left this billing period."""
    async with httpx.AsyncClient(transport=transport, timeout=20) as c:
        r = await c.get(f"{voice.API}/user/subscription", headers=voice._headers())
    if r.status_code != 200:
        raise voice.VoiceError(f"ElevenLabs refused the balance check ({r.status_code}).")
    d = r.json()
    used, limit = int(d["character_count"]), int(d["character_limit"])
    return {"used": used, "limit": limit, "left": limit - used, "tier": d.get("tier"),
            "resets_at": d.get("next_character_count_reset_unix"), "floor": voice.floor()}


async def runpod(ledger: Ledger, cap_usd: float, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """This month's ledger spend against Oni's cap, and the RunPod account balance (read-only query)."""
    out: dict[str, Any] = {"month": current_month(), "spent": round(ledger.month_total("runpod"), 4), "cap": cap_usd}
    key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not key:
        out["account_error"] = "RUNPOD_API_KEY is not set in Oni's .env."
        return out
    async with httpx.AsyncClient(transport=transport, timeout=20) as c:
        r = await c.post(RUNPOD_GRAPHQL, headers={"Authorization": f"Bearer {key}"},
                         json={"query": "{ myself { clientBalance currentSpendPerHr } }"})
    me = (r.json().get("data") or {}).get("myself") if r.status_code == 200 else None
    if not me:
        out["account_error"] = f"RunPod refused the balance check ({r.status_code})."
    else:
        out["balance"] = round(float(me.get("clientBalance") or 0), 4)
        out["spend_per_hour"] = float(me.get("currentSpendPerHr") or 0)
    return out


class Limits:
    """Reads all four, caching the remote ones for :data:`CACHE_SECONDS` (Refresh bypasses the cache)."""

    def __init__(self, usage: Any, ledger: Ledger, cap_usd: float, sessions: Path = CODEX_SESSIONS,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.usage, self.ledger, self.cap, self.sessions, self.transport = usage, ledger, cap_usd, sessions, transport
        self._remote: tuple[float, dict[str, Any]] | None = None

    async def _guard(self, coro: Any) -> dict[str, Any]:
        try:
            return await coro
        except Exception as e:  # noqa: BLE001 - one provider's failure is shown on its card, never raised
            return {"error": str(e) or type(e).__name__}

    async def read(self, fresh: bool = False) -> dict[str, Any]:
        if fresh or self._remote is None or time.time() - self._remote[0] > CACHE_SECONDS:
            eleven, pod = await asyncio.gather(self._guard(elevenlabs(self.transport)),
                                               self._guard(runpod(self.ledger, self.cap, self.transport)))
            self._remote = (time.time(), {"elevenlabs": eleven, "runpod": pod})
        return {"claude": claude(self.usage.snapshot), "codex": codex_now(self.usage.codex, self.sessions), **self._remote[1],
                "read_at": self._remote[0]}

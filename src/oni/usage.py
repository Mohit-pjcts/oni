"""Subscription usage tracking from the CLI's rate-limit events.

The Claude CLI emits a ``RateLimitEvent`` whenever its window state changes. Its
``raw["unifiedWindows"]`` carries the fraction used of the rolling 5-hour and 7-day
windows (the typed ``utilization`` field is ``None``; verified live in spikes/spike_sdk.py).
Background jobs (automations, the proactive brief) consult
:func:`should_defer_background` so they never starve live use (PLAN decision 16) and so they all
pause while Claude cannot run at all (:mod:`oni.outage`).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from oni.outage import OutageMonitor

BACKGROUND_DEFER_ABOVE = 0.70


@dataclass
class UsageSnapshot:
    five_hour: float | None = None  # fraction used, 0..1
    seven_day: float | None = None
    status: str = "unknown"  # allowed | allowed_warning | rejected | unknown
    resets_at: int | None = None  # unix seconds, when the limiting window resets
    seen_at: float = 0.0

    @property
    def limited(self) -> bool:
        return self.status == "rejected"


class CodexUsage:
    """How much of the ChatGPT plan is used, as Codex itself reports it, and whether Codex could answer lately."""

    FIVE_HOUR_BELOW, WEEKLY_BELOW = 0.80, 0.90  # background work leaves the rest to conversations, see ``spare``
    RETRY_S = 15 * 60

    def __init__(self) -> None:
        self.five_hour: dict[str, Any] | None = None  # {used: 0..1, window_minutes, resets_at}
        self.weekly: dict[str, Any] | None = None
        self.plan: str | None = None
        self.credits: str | None = None
        self.seen_at = 0.0
        self.blocked_until = 0.0

    def update(self, limits: dict[str, Any]) -> None:
        """Fold in one of the app server's rate-limit records. They can be partial: what is missing is unchanged."""
        for raw in (limits.get("primary"), limits.get("secondary")):
            if isinstance(raw, dict) and raw.get("usedPercent") is not None:
                minutes = raw.get("windowDurationMins")
                window = {"used": float(raw["usedPercent"]) / 100, "window_minutes": minutes, "resets_at": raw.get("resetsAt")}
                if (minutes or 300) <= 24 * 60:
                    self.five_hour = window
                else:
                    self.weekly = window
        self.plan = limits.get("planType") or self.plan
        if isinstance(credits := limits.get("credits"), dict):
            self.credits = credits.get("balance") if credits.get("hasCredits") else None
        self.seen_at = time.time()

    @staticmethod
    def _used(window: dict[str, Any] | None) -> float:
        """The share used now: a window whose reset time has passed is empty again."""
        if window is None or (window["resets_at"] and window["resets_at"] <= time.time()):
            return 0.0
        return window["used"]

    def resets_at(self) -> int | None:
        """When the fullest window empties."""
        fullest = max((w for w in (self.five_hour, self.weekly) if self._used(w)), key=self._used, default=None)
        return fullest["resets_at"] if fullest else None

    def failed(self, resets_at: int | None = None) -> None:
        """Codex could not answer: unattended work leaves it alone until its limit resets, or for a while."""
        self.blocked_until = resets_at or time.time() + self.RETRY_S

    def worked(self) -> None:
        self.blocked_until = 0.0

    @property
    def ready(self) -> bool:
        """No reason known why Codex would refuse a turn."""
        return time.time() >= self.blocked_until and max(self._used(self.five_hour), self._used(self.weekly)) < 1

    @property
    def spare(self) -> bool:
        """May background work use Codex? Claude's 70% rule keeps jobs from starving live use on a plan that is Oni's alone.
        The ChatGPT plan stands in for days at most, but Mohit codes on it too and its long window refills only once a
        week, so the last tenth of the week and the last fifth of five hours stay for conversations and for them."""
        return self.ready and self._used(self.five_hour) < self.FIVE_HOUR_BELOW and self._used(self.weekly) < self.WEEKLY_BELOW


class UsageTracker:
    """Holds the latest snapshot; updated by the engine as events stream by."""

    def __init__(self) -> None:
        self.snapshot = UsageSnapshot()
        self.codex = CodexUsage()
        self.outage: OutageMonitor | None = None  # set by the server; the Claude engine reports into it

    def update(self, info_raw: dict[str, Any]) -> UsageSnapshot:
        """Fold one rate-limit event's raw dict into the snapshot."""
        windows = info_raw.get("unifiedWindows") or {}
        five = (windows.get("five_hour") or {}).get("utilization")
        seven = (windows.get("seven_day") or {}).get("utilization")
        self.snapshot = UsageSnapshot(
            five_hour=five if five is not None else self.snapshot.five_hour,
            seven_day=seven if seven is not None else self.snapshot.seven_day,
            status=str(info_raw.get("status", "unknown")),
            resets_at=info_raw.get("resetsAt"),
            seen_at=time.time(),
        )
        return self.snapshot

    def should_defer_background(self) -> bool:
        """True when background work should wait: Claude is down, or live use needs the headroom."""
        if self.outage is not None and self.outage.state() is not None:
            return True
        s = self.snapshot
        if s.limited:
            return True
        return any(v is not None and v >= BACKGROUND_DEFER_ABOVE for v in (s.five_hour, s.seven_day))


def is_rate_limit_error(message_error: str | None, api_error_status: int | None) -> bool:
    """True if a failed turn means "usage limit hit" (the Phase B failover trigger)."""
    return message_error == "rate_limit" or api_error_status == 429

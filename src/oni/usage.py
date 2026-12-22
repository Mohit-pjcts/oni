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


class UsageTracker:
    """Holds the latest snapshot; updated by the engine as events stream by."""

    def __init__(self) -> None:
        self.snapshot = UsageSnapshot()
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

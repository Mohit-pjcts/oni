"""Subscription usage tracking from the CLI's rate-limit events.

The Claude CLI emits a ``RateLimitEvent`` whenever its window state changes. Its
``raw["unifiedWindows"]`` carries the fraction used of the rolling 5-hour and 7-day
windows (the typed ``utilization`` field is ``None``; verified live in spikes/spike_sdk.py).
Background work consults :meth:`UsageTracker.should_defer_background` so it never starves live use (PLAN
decision 16) and pauses while Claude cannot run at all (:mod:`oni.outage`). Jobs Mohit asked for (automations,
the brief) use :meth:`UsageTracker.should_defer_job`: those go on with Codex while Claude is at its limit or
signed out.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any

from oni import caps

if TYPE_CHECKING:
    from oni.outage import OutageMonitor

log = logging.getLogger(__name__)

# Shares of the 5-hour window and of the week above which background work waits. The week's line is higher: one that is 70% used
# can have days to go, and all housekeeping together takes under 1% of what Oni uses, so pausing it saved nothing and Oni
# remembered nothing meanwhile.
BACKGROUND_DEFER_ABOVE = (0.70, 0.90)
NO_RESET_TIME_S = 15 * 60  # a limit that came without a reset time is tried again after this


@dataclass
class UsageSnapshot:
    five_hour: float | None = None  # fraction used, 0..1
    seven_day: float | None = None
    status: str = "unknown"  # allowed | allowed_warning | rejected | unknown
    resets_at: int | None = None  # unix seconds, when the limiting window resets
    seen_at: float = 0.0
    five_hour_resets_at: int | None = None  # each window's own reset
    seven_day_resets_at: int | None = None

    @property
    def limited(self) -> bool:
        return self.status == "rejected"

    def current(self) -> tuple[float | None, float | None]:
        """What is known of both windows now. A share from before a window's reset says nothing about the new one."""
        now = time.time()
        five_reset = self.five_hour_resets_at or self.resets_at
        return (None if five_reset and five_reset <= now else self.five_hour,
                None if self.seven_day_resets_at and self.seven_day_resets_at <= now else self.seven_day)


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
            if isinstance(raw, dict) and isinstance(raw.get("usedPercent"), (int, float)):
                minutes, resets = (n if isinstance(n := raw.get(key), (int, float)) else None for key in ("windowDurationMins", "resetsAt"))
                window = {"used": float(raw["usedPercent"]) / 100, "window_minutes": minutes, "resets_at": resets}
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
    def back_at(self) -> float | None:
        """While it cannot answer: when it may again (its own reset time, or the next try). None if it can."""
        if self.ready:
            return None
        full = [w["resets_at"] for w in (self.five_hour, self.weekly) if w is not None and self._used(w) >= 1 and w["resets_at"]]
        return max((t for t in (self.blocked_until, *full) if t > time.time()), default=None)

    @property
    def plenty(self) -> bool:
        """Codex said within the last five minutes that there is enough left, so the next turn need not ask."""
        return self.ready and time.time() - self.seen_at < 300 and max(self._used(self.five_hour), self._used(self.weekly)) < 0.9

    @property
    def spare(self) -> bool:
        """May background work use Codex? Claude's 70% rule keeps jobs from starving live use on a plan that is Oni's alone.
        The ChatGPT plan stands in for days at most, but Mohit codes on it too and its long window refills only once a
        week, so the last tenth of the week and the last fifth of five hours stay for conversations and for them."""
        return self.ready and self._used(self.five_hour) < self.FIVE_HOUR_BELOW and self._used(self.weekly) < self.WEEKLY_BELOW


class UsageTracker:
    """Holds the latest snapshot; updated by the engine as events stream by."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path  # kept over a restart, or the 70% rule would be blind until the next turn
        self.snapshot = self._restore()
        self.codex = CodexUsage()
        self.outage: OutageMonitor | None = None  # set by the server; the Claude engine reports into it
        self.stand_in = False  # set by the failover engine: Codex is there to take over

    def _restore(self) -> UsageSnapshot:
        if self._path is None or not self._path.exists():
            return UsageSnapshot()
        try:
            saved = json.loads(self._path.read_text())
            return UsageSnapshot(**{f.name: saved[f.name] for f in fields(UsageSnapshot) if f.name in saved})
        except (OSError, ValueError, TypeError):
            log.warning("the saved usage could not be read; starting without it")
            return UsageSnapshot()

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self.snapshot)))
            os.replace(tmp, self._path)
        except OSError:
            log.warning("the usage could not be saved")

    def update(self, info_raw: dict[str, Any]) -> UsageSnapshot:
        """Fold one rate-limit event's raw dict into the snapshot."""
        windows = info_raw.get("unifiedWindows") or {}
        five_window, seven_window = windows.get("five_hour") or {}, windows.get("seven_day") or {}
        five, seven = five_window.get("utilization"), seven_window.get("utilization")
        self.snapshot = UsageSnapshot(
            five_hour=five if five is not None else self.snapshot.five_hour,
            seven_day=seven if seven is not None else self.snapshot.seven_day,
            status=str(info_raw.get("status", "unknown")),
            resets_at=info_raw.get("resetsAt"),
            seen_at=time.time(),
            five_hour_resets_at=five_window.get("resetsAt") or self.snapshot.five_hour_resets_at,
            seven_day_resets_at=seven_window.get("resetsAt") or self.snapshot.seven_day_resets_at,
        )
        self._save()
        return self.snapshot

    def claude_blocked(self) -> str | None:
        """Why Claude is known to refuse a turn right now: ``login``, ``rate_limit``, or None. A crash is no such reason:
        the next turn may well work."""
        down = self.outage.state() if self.outage is not None else None
        if down is not None and down["kind"] == "login":
            return "login"
        s, now = self.snapshot, time.time()
        if s.limited and (s.resets_at > now if s.resets_at else now - s.seen_at < NO_RESET_TIME_S):
            return "rate_limit"
        return None

    def codex_answers(self) -> bool:
        """True while Codex is the one that answers Mohit."""
        return self.stand_in and self.codex.ready and self.claude_blocked() is not None

    def should_defer_background(self) -> bool:
        """True when work only Claude does should wait: Claude is down, or live use needs the headroom."""
        if self.outage is not None and self.outage.state() is not None:
            return True
        if self.claude_blocked():
            return True
        lines = zip(("claude_five_hour", "claude_week"), self.snapshot.current(), BACKGROUND_DEFER_ABOVE, strict=True)
        return any(used is not None and used >= line and self._cap(name) for name, used, line in lines)

    def _cap(self, name: str) -> bool:
        """Is this limit of Oni's own on? Mohit switches them in the Cost tab (:mod:`oni.caps`)."""
        return self._path is None or caps.on(self._path.parent, name)

    def should_defer_job(self) -> bool:
        """The same for a job Mohit asked for, which Codex can do while Claude cannot. Claude merely being busy (the 70%
        rule) still means waiting: that passes by itself within hours."""
        return self.should_defer_background() and not (self.codex_answers() and (self.codex.spare or not self._cap("codex")))


def is_rate_limit_error(message_error: str | None, api_error_status: int | None) -> bool:
    """True if a failed turn means "usage limit hit" (the Phase B failover trigger)."""
    return message_error == "rate_limit" or api_error_status == 429

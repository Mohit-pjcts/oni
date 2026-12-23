"""Material-change alerts (PLAN decision 21, second half): tell Mohit's own phone when his calendar materially changes.

Deliberately NOT model-driven. Each opted-in source is snapshotted by plain code and diffed against what was last seen,
so it costs no tokens, cannot be talked into anything by event text, and de-duplicates durably (item id + signature).
What counts as material: a new event, a changed event (title/time/place), a removed one that was still in the future, and
a heads-up shortly before an event starts. The first check after enabling only records a baseline (no alert storm).
Delivery goes through :class:`~oni.notify.Notifier` (Mohit's own handle only). Quiet hours HOLD alerts and release them
afterwards, dropping any whose event has already passed. Only Apple Calendar is wired; add a source by returning Items.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from oni.brief import in_quiet_hours
from oni.config import get_settings
from oni.db import connect
from oni.notify import Notifier
from oni.scheduler import HKT

SCHEMA = """
CREATE TABLE IF NOT EXISTS alert_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER NOT NULL DEFAULT 0,
    quiet_start INTEGER NOT NULL DEFAULT 23, quiet_end INTEGER NOT NULL DEFAULT 7, lead_minutes INTEGER NOT NULL DEFAULT 30
);
INSERT OR IGNORE INTO alert_settings(id) VALUES (1);
CREATE TABLE IF NOT EXISTS alert_seen (
    source TEXT NOT NULL, item_id TEXT NOT NULL, sig TEXT NOT NULL, title TEXT NOT NULL, when_ts REAL, line TEXT NOT NULL,
    PRIMARY KEY (source, item_id)
);
CREATE TABLE IF NOT EXISTS alert_baseline (source TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS alert_sent (key TEXT PRIMARY KEY, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS alert_pending (key TEXT PRIMARY KEY, line TEXT NOT NULL, expires REAL);
CREATE TABLE IF NOT EXISTS alert_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, text TEXT NOT NULL, delivered INTEGER NOT NULL, note TEXT NOT NULL DEFAULT ''
);
"""
MAX_LINES = 6
CAL_LINE = re.compile(r"^- (?P<title>.*?) \| (?P<start>.*?) → (?P<end>.*?) \| calendar=(?P<cal>.*?) \| id=(?P<id>[^|]*?)(?: \| location=(?P<loc>.*))?$")
WHEN = re.compile(r"(\d{1,2}) ([A-Za-z]+) (\d{4}) at (\d{1,2}):(\d{2})")


@dataclass(frozen=True)
class Item:
    source: str
    id: str
    title: str
    when: float | None  # epoch seconds of the start, if it could be parsed
    detail: str  # what is shown to Mohit and what makes an item "changed" (time, place)


def _clip(text: str, n: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _parse_when(display: str) -> float | None:
    m = WHEN.search(display)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m[1]} {m[2]} {m[3]} {m[4]}:{m[5]}", "%d %B %Y %H:%M").replace(tzinfo=HKT).timestamp()
    except ValueError:
        return None


def parse_calendar(raw: str, source: str = "Calendar") -> list[Item]:
    """Parse :func:`oni.tools.mac_tools.calendar_list_events` output into Items (unparseable lines are skipped)."""
    items = []
    for line in raw.splitlines():
        m = CAL_LINE.match(line.strip())
        if m:
            where = f" @ {m['loc']}" if m["loc"] else ""
            items.append(Item(source, m["id"], m["title"], _parse_when(m["start"]), f"{m['start']}{where}"))
    return items


def _sig(item: Item) -> str:
    return hashlib.sha1(f"{item.title}|{item.detail}".encode()).hexdigest()[:16]


def _default_calendar_fetch() -> str:
    from oni.tools.mac_tools import calendar_list_events

    return calendar_list_events(2)


class AlertService:
    def __init__(self, notifier: Notifier | None = None, fetch: Callable[[], str] = _default_calendar_fetch,
                 path=None, clock: Callable[[], float] = time.time) -> None:
        self._db = connect(path or get_settings().db_path("alerts.sqlite"))
        self._db.executescript(SCHEMA)
        self.notifier, self.fetch, self.clock = notifier or Notifier(), fetch, clock

    # ---- settings / history -----------------------------------------------------------
    def settings(self) -> dict[str, Any]:
        r = self._db.execute("SELECT enabled, quiet_start, quiet_end, lead_minutes FROM alert_settings WHERE id=1").fetchone()
        return {**dict(r), "enabled": bool(r["enabled"])}

    def update(self, enabled: bool | None = None, quiet_start: int | None = None, quiet_end: int | None = None,
               lead_minutes: int | None = None) -> dict[str, Any]:
        cur = self.settings()
        new = {"enabled": cur["enabled"] if enabled is None else enabled,
               "quiet_start": cur["quiet_start"] if quiet_start is None else quiet_start,
               "quiet_end": cur["quiet_end"] if quiet_end is None else quiet_end,
               "lead_minutes": cur["lead_minutes"] if lead_minutes is None else lead_minutes}
        if not (0 <= new["quiet_start"] <= 23 and 0 <= new["quiet_end"] <= 23 and 5 <= new["lead_minutes"] <= 240):
            raise ValueError("quiet hours must be 0-23 (HKT) and the heads-up lead 5-240 minutes")
        if enabled and not cur["enabled"]:
            self._db.execute("DELETE FROM alert_baseline")  # re-enabling starts from a fresh baseline: no stale diff
        self._db.execute("UPDATE alert_settings SET enabled=?, quiet_start=?, quiet_end=?, lead_minutes=? WHERE id=1",
                         (int(new["enabled"]), new["quiet_start"], new["quiet_end"], new["lead_minutes"]))
        return self.settings()

    def history(self, limit: int = 30) -> list[dict[str, Any]]:
        return [dict(r) for r in self._db.execute("SELECT * FROM alert_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]

    def delete_history(self, entry_id: int | None = None) -> None:
        self._db.execute("DELETE FROM alert_history" + ("" if entry_id is None else " WHERE id=?"), () if entry_id is None else (entry_id,))

    # ---- checking ----------------------------------------------------------------------
    def _queue(self, key: str, line: str, expires: float | None) -> None:
        if self._db.execute("SELECT 1 FROM alert_sent WHERE key=?", (key,)).fetchone():
            return
        self._db.execute("INSERT OR IGNORE INTO alert_pending(key, line, expires) VALUES (?,?,?)", (key, line, expires))

    def _diff(self, items: list[Item], now: float, lead_s: float) -> None:
        source = items[0].source if items else "Calendar"
        seen = {r["item_id"]: r for r in self._db.execute("SELECT * FROM alert_seen WHERE source=?", (source,)).fetchall()}
        current = {i.id: i for i in items}
        cite = f"[{source}]"
        for i in items:
            sig = _sig(i)
            old = seen.get(i.id)
            future = i.when is None or i.when > now
            if old is None and future:
                self._queue(f"new:{i.id}:{sig}", f"New: {_clip(i.title)}, {i.detail} {cite}", i.when)
            elif old is not None and old["sig"] != sig and future:
                self._queue(f"chg:{i.id}:{sig}", f"Changed: {_clip(i.title)}, now {i.detail} {cite}", i.when)
            if i.when is not None and 0 < i.when - now <= lead_s:
                mins = max(1, round((i.when - now) / 60))
                self._queue(f"soon:{i.id}:{int(i.when)}", f"In {mins} min: {_clip(i.title)} {cite}", i.when)
            self._db.execute("INSERT OR REPLACE INTO alert_seen(source, item_id, sig, title, when_ts, line) VALUES (?,?,?,?,?,?)",
                             (source, i.id, sig, i.title, i.when, i.detail))
        for item_id, old in seen.items():
            if item_id not in current:
                if old["when_ts"] is not None and old["when_ts"] > now:  # it had not happened yet: removed or cancelled
                    self._queue(f"gone:{item_id}:{old['sig']}", f"Removed: {_clip(old['title'])}, was {old['line']} {cite}", old["when_ts"])
                self._db.execute("DELETE FROM alert_seen WHERE source=? AND item_id=?", (source, item_id))

    async def check(self, now: float | None = None, force: bool = False) -> dict[str, Any]:
        """One pass: snapshot, diff, queue, then deliver what is deliverable. Returns a small status dict."""
        now = self.clock() if now is None else now
        s = self.settings()
        if not s["enabled"] and not force:
            return {"status": "off"}
        raw = await asyncio.to_thread(self.fetch)  # Calendar takes up to 9 s, and nothing else may wait for it
        if raw.startswith("Error:"):
            return {"status": "error", "error": raw[:200]}
        items = parse_calendar(raw)
        if not self._db.execute("SELECT 1 FROM alert_baseline WHERE source='Calendar'").fetchone():
            for i in items:  # first look after enabling: remember, say nothing
                self._db.execute("INSERT OR REPLACE INTO alert_seen(source, item_id, sig, title, when_ts, line) VALUES (?,?,?,?,?,?)",
                                 (i.source, i.id, _sig(i), i.title, i.when, i.detail))
            self._db.execute("INSERT INTO alert_baseline(source) VALUES ('Calendar')")
            return {"status": "baseline", "items": len(items)}
        self._diff(items, now, s["lead_minutes"] * 60)
        return await self._deliver(now, s)

    async def _deliver(self, now: float, s: dict[str, Any]) -> dict[str, Any]:
        self._db.execute("DELETE FROM alert_pending WHERE expires IS NOT NULL AND expires < ?", (now,))  # event already over
        pending = self._db.execute("SELECT * FROM alert_pending ORDER BY expires IS NULL, expires LIMIT ?", (MAX_LINES,)).fetchall()
        if not pending:
            return {"status": "quiet-nothing-to-say"}
        if in_quiet_hours(datetime.fromtimestamp(now, HKT).hour, s["quiet_start"], s["quiet_end"]):
            return {"status": "held", "pending": len(pending)}
        text = "\n".join(r["line"] for r in pending)
        sent = await asyncio.to_thread(self.notifier.notify, text)
        ok = sent.startswith("Notified")
        self._db.execute("INSERT INTO alert_history(created_at, text, delivered, note) VALUES (?,?,?,?)", (now, text, int(ok), "" if ok else sent))
        if ok:  # only a delivered alert is consumed; a failed send is retried next pass
            for r in pending:
                self._db.execute("INSERT OR IGNORE INTO alert_sent(key, created_at) VALUES (?,?)", (r["key"], now))
                self._db.execute("DELETE FROM alert_pending WHERE key=?", (r["key"],))
        return {"status": "sent" if ok else "send-failed", "lines": len(pending)}

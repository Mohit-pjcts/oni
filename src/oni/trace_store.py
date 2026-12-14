"""Per-turn trace: every tool call, result, approval, taint and error of a turn, for the dashboard's History tab.

A turn's events stream to the client and are then gone; the transcript keeps only the final text. This store is the
record of what Oni actually DID (which tools it called with what inputs, what came back, how long it took), which is
the only way to answer "why did it do that?" afterwards. Best effort: a failed write is logged and never changes a
turn. Reading it back exposes full tool inputs, so the endpoints are loopback-only (``local_only.py``).
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from oni.config import get_settings
from oni.db import Db, connect
from oni.events import Event

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS trace_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    turn_id   TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    ts        REAL NOT NULL,
    type      TEXT NOT NULL,
    data      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trace_turn ON trace_events(turn_id, id);
CREATE INDEX IF NOT EXISTS idx_trace_thread ON trace_events(thread_id, id);
"""
KEPT = {"prompt", "turn_started", "text", "tool_use", "tool_result", "approval_request", "approval_resolved",
        "taint", "result", "error", "engine_switch"}  # not "thinking" (large, private) or "usage" (noise)
MAX_FIELD = 4000  # characters kept per string field
STAGE_RUN = re.compile(r"\brun-[\w-]+")  # Backstage prints "Backstage run run-jev-..." and Stage logs under that id
SPOKEN_SUFFIX = re.compile(r"\n*\(This will be read aloud:.*\)\s*$", re.S)  # the voice endpoint's instruction to Oni, not Mohit's words
STAGE_TOOLS = ("backstage", "iphone")  # tool names (after the MCP prefix) whose output names a Stage run


def _iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(ts, UTC).isoformat()


def _short(name: str) -> str:
    """`mcp__oni__backstage` -> `backstage`: the History rows show the tool, not the transport."""
    return name.removeprefix("mcp__oni__")


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_FIELD:
        return value[:MAX_FIELD] + f"… [+{len(value) - MAX_FIELD} chars]"
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v) for v in value]
    return value


class TraceStore:
    def __init__(self, path: Path | None = None) -> None:
        self._db: Db = connect(path or get_settings().db_path("traces.sqlite"))
        self._db.executescript(SCHEMA)

    @staticmethod
    def new_turn_id() -> str:
        return uuid.uuid4().hex[:12]

    def record(self, turn_id: str, thread_id: str, event: Event) -> None:
        if event.type not in KEPT:
            return
        try:
            self._db.execute(
                "INSERT INTO trace_events(turn_id, thread_id, ts, type, data) VALUES (?,?,?,?,?)",
                (turn_id, thread_id, event.ts, event.type, json.dumps(_clip(event.data), default=str)),
            )
        except Exception:
            log.warning("trace write failed", exc_info=True)

    def record_prompt(self, turn_id: str, thread_id: str, prompt: str) -> None:
        self.record(turn_id, thread_id, Event("prompt", {"text": prompt}))

    # -- reading ---------------------------------------------------------------------
    def turns(self, thread_id: str | None = None, limit: int = 50) -> list[dict]:
        """Newest-first summaries, one per turn."""
        where, args = ("WHERE thread_id=?", (thread_id,)) if thread_id else ("", ())
        ids = self._db.execute(
            f"SELECT turn_id, MIN(id) first FROM trace_events {where} GROUP BY turn_id ORDER BY first DESC LIMIT ?",
            (*args, limit),
        ).fetchall()
        return [self._summary(r["turn_id"]) for r in ids]

    def _events(self, turn_id: str) -> list[dict]:
        rows = self._db.execute("SELECT * FROM trace_events WHERE turn_id=? ORDER BY id", (turn_id,)).fetchall()
        return [{"type": r["type"], "ts": r["ts"], "thread_id": r["thread_id"], "data": json.loads(r["data"])} for r in rows]

    def _summary(self, turn_id: str) -> dict:
        ev = self._events(turn_id)
        by = {t: [e for e in ev if e["type"] == t] for t in KEPT}
        res = (by["result"] or [{"data": {}}])[-1]["data"]
        err = by["error"][-1]["data"] if by["error"] else None
        return {
            "turn_id": turn_id, "thread_id": ev[0]["thread_id"], "started_at": ev[0]["ts"],
            "duration_s": round(ev[-1]["ts"] - ev[0]["ts"], 2),
            "prompt": (by["prompt"][0]["data"].get("text", "") if by["prompt"] else "")[:200],
            "tools": len(by["tool_use"]), "tool_errors": sum(not e["data"].get("ok", True) for e in by["tool_result"]),
            "tainted": bool(by["taint"]), "approvals": len(by["approval_request"]),
            "status": "error" if err and not res else ("ok" if res else "running"),
            "error": err["message"] if err else None, "cost_usd": res.get("cost_usd"),
        }

    def turn(self, turn_id: str) -> dict | None:
        """Full ordered timeline; each tool_use is joined with its result and the time it took."""
        ev = self._events(turn_id)
        if not ev:
            return None
        results = {e["data"].get("id"): e for e in ev if e["type"] == "tool_result"}
        steps = []
        for e in ev:
            if e["type"] == "tool_result":
                continue  # folded into its tool_use below
            step = {"type": e["type"], "ts": e["ts"], "data": e["data"]}
            if e["type"] == "tool_use":
                r = results.get(e["data"].get("id"))
                step["result"] = None if r is None else {**r["data"], "took_s": round(r["ts"] - e["ts"], 2)}
            steps.append(step)
        return {"summary": self._summary(turn_id), "steps": steps}

    # -- the History tab's conversation view ---------------------------------------------
    def thread_trace(self, thread_id: str, limit: int = 30, before: int | None = None) -> dict:
        """One thread's turns as the dashboard's Conversation view reads them: oldest first, each turn a prompt, an
        ordered list of events (assistant text, tool calls joined with their results, approvals, taint, errors) and the
        final reply. ``index`` is the turn's position in the thread, so "load earlier" can page with ``before``."""
        order = [r["turn_id"] for r in self._db.execute(
            "SELECT turn_id FROM trace_events WHERE thread_id=? GROUP BY turn_id ORDER BY MIN(id)", (thread_id,)).fetchall()]
        stop = len(order) if before is None else max(0, min(before, len(order)))
        start = max(0, stop - limit)
        return {"thread_id": thread_id, "total_turns": len(order),
                "turns": [self._conversation_turn(i, order[i]) for i in range(start, stop)]}

    def conversation_turn(self, turn_id: str) -> dict | None:
        """One turn in the Conversation shape (assistant text, tool calls with results, approvals, taint)."""
        if not self._db.execute("SELECT 1 FROM trace_events WHERE turn_id=? LIMIT 1", (turn_id,)).fetchone():
            return None
        return self._conversation_turn(0, turn_id)

    def _conversation_turn(self, index: int, turn_id: str) -> dict:
        ev = self._events(turn_id)
        results = {e["data"].get("id"): e for e in ev if e["type"] == "tool_result"}
        prompt = next((e["data"].get("text", "") for e in ev if e["type"] == "prompt"), None)
        events: list[dict] = []
        reply: str | None = None
        for e in ev:
            d, kind = e["data"], e["type"]
            if kind == "text":
                events.append({"kind": "assistant", "text": d.get("text", ""), "agent": d.get("agent") or "oni",
                               "started_at": _iso(e["ts"])})
            elif kind == "tool_use":
                events.append(self._tool_event(e, results.get(d.get("id"))))
            elif kind == "approval_request":
                events.append({"kind": "context", "label": f"Approval requested: {_short(str(d.get('tool', '')))}",
                               "content": f"{d.get('reason', '')}\n\n{json.dumps(d.get('input'), indent=2, default=str)}".strip()})
            elif kind == "approval_resolved":
                events.append({"kind": "context", "label": "Approval answered",
                               "content": "approved" if d.get("approved") else "declined"})
            elif kind == "taint":
                events.append({"kind": "context", "label": "Turn tainted", "content": f"{d.get('tool', '')}: {d.get('reason', '')}"})
            elif kind == "engine_switch":
                events.append({"kind": "context", "label": "Engine switched", "content": f"{d.get('from')} to {d.get('to')}: {d.get('reason', '')}"})
            elif kind == "error":
                events.append({"kind": "assistant", "text": "", "status": "error", "error": d.get("message", "error"),
                               "started_at": _iso(e["ts"])})
            elif kind == "result":
                reply = d.get("text") or None
        return {"index": index, "user": None if prompt is None else {"content": SPOKEN_SUFFIX.sub("", prompt)}, "events": events, "reply": reply}

    @staticmethod
    def _tool_event(use: dict, result: dict | None) -> dict:
        d = use["data"]
        out = None if result is None else result["data"].get("preview")
        ok = None if result is None else result["data"].get("ok", True)
        name = _short(str(d.get("name", "")))
        event = {
            "kind": "tool", "id": str(d.get("id", "")), "agent": d.get("agent") or "oni", "name": name, "input": d.get("input"),
            "output": out, "status": "pending" if result is None else ("ok" if ok else "error"),
            "error": None if ok is not False else (out or "failed"),
            "started_at": _iso(use["ts"]), "ended_at": None if result is None else _iso(result["ts"]),
            "duration_ms": None if result is None else round((result["ts"] - use["ts"]) * 1000),
        }
        if name.startswith(STAGE_TOOLS) and isinstance(out, str) and (m := STAGE_RUN.search(out)):
            event["stage_run_id"] = m.group(0)
        return event

    def tainted_since(self, thread_id: str, since: float) -> bool:
        """True if untrusted content reached the main agent in this thread at or after ``since``."""
        row = self._db.execute("SELECT 1 FROM trace_events WHERE thread_id=? AND type='taint' AND ts>=? LIMIT 1", (thread_id, since)).fetchone()
        return row is not None

    # -- the Cost tab -----------------------------------------------------------------------
    def cost_windows(self, now: float | None = None) -> dict:
        """Turns and the SDK's own cost estimate per window. On the subscription the dollar figure is what the same
        usage would cost at API prices, not a charge."""
        now = now or time.time()
        midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        rows = self._db.execute("SELECT ts, data FROM trace_events WHERE type='result'").fetchall()
        out = {}
        for key, since in (("today", midnight), ("week", now - 7 * 86400), ("all_time", 0.0)):
            costs = [json.loads(r["data"]).get("cost_usd") or 0.0 for r in rows if r["ts"] >= since]
            out[key] = {"turns": len(costs), "usd": round(sum(costs), 4)}
        return out

"""Per-turn trace: every tool call, result, approval, taint and error of a turn, for the dashboard's History tab.

A turn's events stream to the client and are then gone; the transcript keeps only the final text. This store is the
record of what Oni actually DID (which tools it called with what inputs, what came back, how long it took), which is
the only way to answer "why did it do that?" afterwards. Best effort: a failed write is logged and never changes a
turn. Reading it back exposes full tool inputs, so the endpoints are loopback-only (``local_only.py``).
"""

from __future__ import annotations

import json
import logging
import uuid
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
        except Exception:  # noqa: BLE001 - tracing must never break a turn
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

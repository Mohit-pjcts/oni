"""What uses the plan's limits: the tokens of every turn, by kind of work and by Space, for the Cost tab.

Anthropic and OpenAI only say what share of a window is gone, not what took it. This counts Oni's side of it: tokens by
model, split into new input, input read from the cache, input written to the cache, and output. Those four do not weigh the
same (against new input, reading the cache counts about a tenth and output about five times), so a plain sum would name the
wrong culprit. Shares therefore use ``weight``: the list price the CLI works out for a call. Nobody pays it, the plan is a
subscription; it is only the best public hint at how much a call takes, so every share is an estimate and is shown as one.

It has a file of its own (``tokens.sqlite``), so no store that already holds something changes. Best effort: a failed write is
logged and never changes a turn. It holds numbers and Space names, no text.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from oni.db import Db, connect
from oni.scheduler import HKT
from oni.spaces import NO_SPACE

if TYPE_CHECKING:
    from oni.engine.base import TurnRequest

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS used (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    turn_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    space       TEXT,                       -- NULL: work that belongs to no conversation
    engine      TEXT NOT NULL,
    model       TEXT NOT NULL,
    fresh       INTEGER NOT NULL,
    cache_read  INTEGER NOT NULL,
    cache_write INTEGER NOT NULL,
    output      INTEGER NOT NULL,
    weight      REAL NOT NULL               -- comparable within one engine only
);
CREATE INDEX IF NOT EXISTS idx_used_ts ON used(ts);
CREATE TABLE IF NOT EXISTS totals (          -- a session's running totals, as its engine last reported them
    session_id TEXT NOT NULL, model TEXT NOT NULL, ts REAL NOT NULL,
    fresh INTEGER NOT NULL, cache_read INTEGER NOT NULL, cache_write INTEGER NOT NULL, output INTEGER NOT NULL, weight REAL NOT NULL,
    PRIMARY KEY (session_id, model)
);
"""
TOKENS = ("fresh", "cache_read", "cache_write", "output")
FIELDS = (*TOKENS, "weight")
FORGET_TOTALS_S = 30 * 86400  # a session that is resumed even later is counted from its own report of the turn
CHANNEL_KIND = {"talk": "talk", "cli": "terminal", "phone": "phone", "scheduled": "scheduled"}  # any other: chat
Use = dict[str, float]  # one value per name in FIELDS


def rough_weight(use: Use) -> float:
    """How the four kinds of token compare when no price came with them. The unit is one new input token."""
    return use["fresh"] + 0.1 * use["cache_read"] + 1.25 * use["cache_write"] + 5 * use["output"]


def claude_use(models: dict[str, Any] | None, turn: dict[str, Any] | None, resumed: bool) -> dict[str, Any]:
    """The ``tokens`` of a Claude ``result`` event. ``models`` are the SDK's running totals for the session, subagents
    included; ``turn`` is what the main agent used in this turn, for a session whose earlier totals nobody wrote down."""
    names = ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens", "costUSD")
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
    return {
        "models": {model: {f: (m or {}).get(n) or 0 for f, n in zip(FIELDS, names, strict=True)} for model, m in (models or {}).items()},
        "turn": {f: (turn or {}).get(k) or 0 for f, k in zip(TOKENS, keys, strict=True)},
        "resumed": resumed,
    }


def codex_use(sessions: Iterable[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """The same for Codex, from (model, its own ``tokenUsage`` total) of each session the turn had: its own and one for each web
    lookup. They end with the turn, and no price comes with them."""
    out: dict[str, Use] = {}
    for model, t in sessions:
        cached, so_far = int(t.get("cachedInputTokens") or 0), out.get(model) or dict.fromkeys(FIELDS, 0)
        use: Use = {"fresh": so_far["fresh"] + int(t.get("inputTokens") or 0) - cached, "cache_read": so_far["cache_read"] + cached,
                    "cache_write": 0, "output": so_far["output"] + int(t.get("outputTokens") or 0)}
        out[model] = use | {"weight": rough_weight(use)}
    return {"models": out, "turn": {}, "resumed": False}


def kind_of(request: TurnRequest) -> str:
    return request.job or CHANNEL_KIND.get(request.channel or "", "chat")


class TokenLog:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._db: Db = connect(path)
        self._db.executescript(SCHEMA)
        self._clock = clock
        self._db.execute("DELETE FROM totals WHERE ts<?", (clock() - FORGET_TOTALS_S,))

    # ---- writing ------------------------------------------------------------------------------

    def turn(self, request: TurnRequest, engine: str, result: dict[str, Any]) -> None:
        """Write down what one turn used, from its ``result`` event."""
        space = None if request.job else request.space or NO_SPACE
        self.add(kind_of(request), engine, result.get("tokens"), result.get("session_id"), space, request.turn_id)

    def add(self, kind: str, engine: str, tokens: dict[str, Any] | None, session_id: str | None = None,
            space: str | None = None, turn_id: str | None = None) -> None:
        if not tokens or not tokens.get("models"):
            return
        turn_id, now = turn_id or uuid.uuid4().hex[:12], self._clock()
        try:
            with self._db.transaction():
                for model, use in self._since_last(tokens, session_id, now).items():
                    if any(use[f] for f in TOKENS):
                        self._db.execute(
                            "INSERT INTO used(ts, turn_id, kind, space, engine, model, fresh, cache_read, cache_write, output, weight)"
                            " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (now, turn_id, kind, space, engine, model, *(use[f] for f in FIELDS)))
        except Exception:
            log.warning("could not write down what a turn used", exc_info=True)

    def _since_last(self, tokens: dict[str, Any], session_id: str | None, now: float) -> dict[str, Use]:
        """This turn's share of the session's running totals, by model."""
        totals: dict[str, Use] = tokens["models"]
        if session_id is None:
            return totals
        before = {r["model"]: dict(r) for r in self._db.execute("SELECT * FROM totals WHERE session_id=?", (session_id,)).fetchall()}
        for model, use in totals.items():
            self._db.execute(
                "INSERT INTO totals(session_id, model, ts, fresh, cache_read, cache_write, output, weight) VALUES (?,?,?,?,?,?,?,?)"
                " ON CONFLICT(session_id, model) DO UPDATE SET ts=excluded.ts, fresh=excluded.fresh, cache_read=excluded.cache_read,"
                " cache_write=excluded.cache_write, output=excluded.output, weight=excluded.weight",
                (session_id, model, now, *(use[f] for f in FIELDS)))
        if not before and tokens.get("resumed"):
            return self._own_report(totals, tokens.get("turn") or {})
        out = {}
        for model, use in totals.items():
            old = before.get(model)
            if old is None or any(use[f] < old[f] for f in TOKENS):  # lower: the totals started over
                out[model] = use
            else:
                out[model] = {f: max(0, use[f] - old[f]) for f in FIELDS}
        return out

    @staticmethod
    def _own_report(totals: dict[str, Use], turn: Use) -> dict[str, Use]:
        """A session that is older than this log: its totals hold turns nobody counted, so take what the main agent reports for
        this turn alone, weighed like the rest of the session."""
        if not any(turn.values()):
            return {}
        model = max(totals, key=lambda m: totals[m]["weight"])
        whole = rough_weight(totals[model])
        return {model: turn | {"weight": totals[model]["weight"] * min(1.0, rough_weight(turn) / whole) if whole else 0.0}}

    # ---- reading ------------------------------------------------------------------------------

    def report(self) -> dict[str, Any]:
        """Today and the last seven days (today included), whole Hong Kong days."""
        midnight = datetime.fromtimestamp(self._clock(), HKT).replace(hour=0, minute=0, second=0, microsecond=0)
        first = self._db.execute("SELECT MIN(ts) AS ts FROM used").fetchone()["ts"]
        week = [dict(r) for r in self._db.execute("SELECT * FROM used WHERE ts>=?", ((midnight - timedelta(days=6)).timestamp(),)).fetchall()]
        return {"since": first, "today": _period([r for r in week if r["ts"] >= midnight.timestamp()]), "week": _period(week)}


def _period(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Each engine on its own: they are two plans with two limits."""
    return {engine: _engine([r for r in rows if r["engine"] == engine]) for engine in sorted({r["engine"] for r in rows})}


def _engine(rows: list[dict[str, Any]]) -> dict[str, Any]:
    whole = _sum(rows, sum(r["weight"] for r in rows))
    read = sum(whole[f] for f in ("fresh", "cache_read", "cache_write"))
    return whole | {
        "cache_share": round(whole["cache_read"] / read, 4) if read else None,
        **{name: _groups(rows, key) for name, key in (("kinds", "kind"), ("spaces", "space"), ("models", "model"))},
    }


def _groups(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """The rows by one of their columns, the biggest user first."""
    weight = sum(r["weight"] for r in rows)
    out = [{"name": name, **_sum([r for r in rows if r[key] == name], weight)} for name in {r[key] for r in rows}]
    return sorted(out, key=lambda g: (-g["share"], str(g["name"])))


def _sum(rows: Iterable[dict[str, Any]], weight: float) -> dict[str, Any]:
    rows = list(rows)
    return {"share": round(sum(r["weight"] for r in rows) / weight, 4) if weight else 0.0, "turns": len({r["turn_id"] for r in rows}),
            **{f: sum(r[f] for r in rows) for f in TOKENS}}

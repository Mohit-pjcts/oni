"""Outages: noticing that Claude cannot run, pausing background work, and telling Mohit once.

Why this exists: the Claude login once expired and 805 background turns failed without a word to Mohit. Everything here
is plain code, because the thing that is broken is the model.

Two kinds of outage: ``login`` (Claude refuses the subscription login; only Mohit can fix it, and Codex answers
meanwhile if it is there) and ``engine`` (Claude cannot run: the CLI does not start, the connection drops, the service errors). A usage limit is neither, it has its own
handling (:mod:`oni.usage`, :mod:`oni.engine.failover`). Only the Claude engine reports here, so a Codex answer never
looks like a recovery.

State lives in its own SQLite file, one row per outage, so a restart neither forgets an outage nor announces it twice.
:meth:`OutageMonitor.failed` and :meth:`~OutageMonitor.succeeded` only write rows; :meth:`~OutageMonitor.tick` does all
the I/O (messages, the recovery probe).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from oni.config import get_settings
from oni.db import connect
from oni.notify import Notifier, tell
from oni.usage import is_rate_limit_error

log = logging.getLogger(__name__)

LOGIN, ENGINE, RATE_LIMIT, TURN = "login", "engine", "rate_limit", "turn"
OUTAGE_KINDS = (LOGIN, ENGINE)
ENGINE_FAILURES = 3  # one crash or dropped connection is noise; this many in a row is an outage
PROBE_MINUTES = (5, 10, 20, 40, 60)  # the wait before each probe; the last one repeats
MAX_MESSAGE = 200

# The CLI's own wording, for errors that arrive without a kind or a status. Only ever matched against error text.
_LOGIN_WORDS = re.compile(
    r"failed to authenticate|not logged in|run /login|invalid api key|authentication_error"
    r"|oauth (?:session|token|account)\b.*\b(?:expired|revoked|invalid)|(?:expired|revoked) oauth", re.IGNORECASE)
# A path can hold spaces (a Space's folder, a note's name), so nothing in the text says where it ends: cut to the closing
# quote if it is quoted, else to the end of the line. The lookbehind leaves URLs alone.
_START = r"(?:file://)?(?:~|/[^\s/'\"`]+)/"
_QUOTED_PATH = re.compile(rf"(['\"`]){_START}.*\1")
_BARE_PATH = re.compile(rf"(?<![\w/]){_START}.*")

SCHEMA = """
CREATE TABLE IF NOT EXISTS outages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL,
    message       TEXT NOT NULL,
    since         REAL NOT NULL,
    cleared_at    REAL,
    start_sent_at REAL,
    clear_sent_at REAL,
    probes        INTEGER NOT NULL DEFAULT 0,
    next_probe_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outage_failures (id INTEGER PRIMARY KEY CHECK (id = 1), count INTEGER NOT NULL);
INSERT OR IGNORE INTO outage_failures(id, count) VALUES (1, 0);
"""

CODEX_ANSWERS = ("Oni can't use Claude: its login on the Mac has expired. Codex is answering meanwhile, and automations, scheduled tasks "
                 "and the brief go on with it; only the memory pass and the Working Logs wait. To fix it, run `claude auth login` in "
                 "Terminal on the Mac. I'll message you when Claude works again.")
WHAT = {LOGIN: "Claude's login on the Mac has expired", ENGINE: "Claude could not run"}
STARTED = {
    LOGIN: "Oni can't use Claude: its login on the Mac has expired. To fix it, run `claude auth login` in Terminal on the "
           "Mac. Background jobs are paused until then. I'll message you when it works again.",
    ENGINE: "Oni can't run Claude right now: several tries in a row failed. Background jobs are paused and I keep "
            "checking. I'll message you when it works again.",
}

# Asks Claude for one word. None when Claude answered, else (kind, message) from :func:`failure_kind`.
Probe = Callable[[], Awaitable[tuple[str, str] | None]]


def failure_kind(error: str | None, status: int | None, text: str, subtype: str = "success") -> str:
    """What a failed Claude call means: ``rate_limit``, ``login``, ``engine``, or ``turn`` (Claude runs, this one turn
    did not work out: too many steps, a refused request). ``subtype`` is the result message's; the CLI reports a failed
    API call as ``success`` with ``is_error`` set."""
    if is_rate_limit_error(error, status):
        return RATE_LIMIT
    if error == "authentication_failed" or status == 401 or _LOGIN_WORDS.search(text):
        return LOGIN
    if error == "invalid_request" or (status is not None and 400 <= status < 500 and status not in (403, 408)):
        return TURN
    if error is None and status is None and subtype != "success":
        return TURN
    return ENGINE


def redact(message: str) -> str:
    """An engine error fit for ``/health`` and an iMessage: one short line, no local paths (they hold note names)."""
    lines = (_BARE_PATH.sub("<path>", _QUOTED_PATH.sub(r"\1<path>\1", line)) for line in message.splitlines())
    line = " ".join(" ".join(lines).split())
    return line if len(line) <= MAX_MESSAGE else line[: MAX_MESSAGE - 1] + "…"


def _lasted(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"


class OutageMonitor:
    def __init__(self, notifier: Notifier, probe: Probe, path=None, clock: Callable[[], float] = time.time,
                 stand_in: Callable[[], bool] = lambda: False) -> None:
        """``stand_in`` says whether Codex is answering in Claude's place, so the message can tell Mohit."""
        self._db = connect(path or get_settings().db_path("outage.sqlite"))
        self._db.executescript(SCHEMA)
        self.notifier, self.probe, self.clock, self.stand_in = notifier, probe, clock, stand_in
        self._ticking = asyncio.Lock()

    # ---- what the Claude engine reports ----------------------------------------------------------

    def failed(self, kind: str, message: str) -> None:
        """Claude could not run. A login failure is an outage at once; an engine failure only after several in a row, and
        Mohit hears of that one only once a probe has confirmed it (:meth:`tick`)."""
        now, message = self.clock(), redact(message)
        self._db.execute("UPDATE outage_failures SET count=count+1")
        if self._open() is not None:
            if kind == LOGIN:  # the clearer diagnosis wins; Mohit was already told that something is wrong
                self._db.execute("UPDATE outages SET kind=?, message=? WHERE cleared_at IS NULL AND kind!=?", (kind, message, kind))
            return
        if kind != LOGIN and self._db.execute("SELECT count FROM outage_failures").fetchone()["count"] < ENGINE_FAILURES:
            return
        self._db.execute(
            "INSERT INTO outages(kind, message, since, next_probe_at) SELECT ?,?,?,?"
            " WHERE NOT EXISTS (SELECT 1 FROM outages WHERE cleared_at IS NULL)",
            (kind, message, now, now + (PROBE_MINUTES[0] * 60 if kind == LOGIN else 0)))
        log.warning("outage started (%s): %s", kind, message)

    def succeeded(self) -> None:
        """Claude answered: whatever was wrong is over."""
        self._db.execute("UPDATE outage_failures SET count=0 WHERE count!=0")
        if self._db.execute("UPDATE outages SET cleared_at=? WHERE cleared_at IS NULL", (self.clock(),)).rowcount:
            log.warning("outage cleared")

    def probe_within(self, seconds: float) -> None:
        """Something is waiting for Claude: check for recovery no later than this from now."""
        at = self.clock() + seconds
        self._db.execute("UPDATE outages SET next_probe_at=? WHERE cleared_at IS NULL AND next_probe_at>?", (at, at))

    # ---- reading ---------------------------------------------------------------------------------

    def _open(self) -> Any:
        return self._db.execute("SELECT * FROM outages WHERE cleared_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()

    def state(self) -> dict[str, Any] | None:
        row = self._open()
        return None if row is None else {k: row[k] for k in ("kind", "since", "message", "next_probe_at")}

    # ---- the ticker ------------------------------------------------------------------------------

    async def tick(self) -> None:
        """Deliver what Mohit has not been told yet, and check for recovery when that is due."""
        async with self._ticking:
            row = self._open()
            if row is None or not self._unconfirmed(row):
                await self._deliver()
                row = self._open()
            if row is not None and self.clock() >= row["next_probe_at"]:
                await self._check_recovery(row["id"])
                await self._deliver()

    @staticmethod
    def _unconfirmed(row: Any) -> bool:
        """An engine outage no probe has looked at yet. One conversation that always breaks can cause it by itself."""
        return row["kind"] == ENGINE and row["next_probe_at"] <= row["since"]

    async def _check_recovery(self, outage_id: int) -> None:
        try:
            failure = await self.probe()
        except Exception as exc:  # noqa: BLE001 - a probe that crashes is an answer: still down
            failure = (ENGINE, str(exc) or type(exc).__name__)
        if failure is None or failure[0] not in OUTAGE_KINDS:  # e.g. a usage limit: the login and the engine both work
            self.succeeded()
            return
        row = self._db.execute("SELECT * FROM outages WHERE id=?", (outage_id,)).fetchone()
        if row["cleared_at"] is not None:
            return  # a real turn worked while the probe was on its way, so its answer is out of date
        tried = row["probes"] + (0 if self._unconfirmed(row) else 1)
        self.failed(*failure)
        wait = PROBE_MINUTES[min(tried, len(PROBE_MINUTES) - 1)] * 60
        self._db.execute("UPDATE outages SET probes=?, next_probe_at=? WHERE id=?", (tried, self.clock() + wait, outage_id))

    async def _deliver(self) -> None:
        """One message when an outage starts and one when it clears. An outage that cleared before its start could be
        delivered needs neither."""
        while (row := self._db.execute(  # read again each time: an outage can clear while a message is being sent
                "SELECT * FROM outages WHERE (cleared_at IS NULL AND start_sent_at IS NULL)"
                " OR (cleared_at IS NOT NULL AND start_sent_at IS NOT NULL AND clear_sent_at IS NULL)"
                " ORDER BY id LIMIT 1").fetchone()) is not None:
            if row["cleared_at"] is None:
                column = "start_sent_at"
                text = CODEX_ANSWERS if row["kind"] == LOGIN and self.stand_in() else STARTED[row["kind"]]
            else:
                column = "clear_sent_at"
                text = (f"Oni can use Claude again (it was out for {_lasted(row['cleared_at'] - row['since'])}). "
                        "Nothing is paused any more.")

            def sent(column: str = column, outage_id: int = row["id"]) -> None:
                self._db.execute(f"UPDATE outages SET {column}=? WHERE id=?", (self.clock(), outage_id))

            if not await tell(self.notifier, text, on_sent=sent):
                return  # still undelivered: the next tick tries again

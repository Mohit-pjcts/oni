"""Spend ledger with hard monthly caps (PLAN decisions 9 and 19).

RunPod never asks per job but is capped at $20/month. :meth:`Ledger.reserve` is the single
choke point: it records a job's *estimated* cost before the job starts and refuses
(fails closed) if the month's total would pass the cap. ``settle`` replaces the estimate
with the real cost afterwards. Reservations are keyed by a job id, so a retry of the same
paid job is idempotent instead of billing twice.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from oni.config import get_settings
from oni.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS spend (
    job_id     TEXT PRIMARY KEY,
    provider   TEXT NOT NULL,
    month      TEXT NOT NULL,
    usd        REAL NOT NULL,
    settled    INTEGER NOT NULL DEFAULT 0,
    note       TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spend_month ON spend(provider, month);
"""


class CapExceeded(Exception):
    """Raised when a reservation would push the month past its cap."""


def current_month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


class Ledger:
    """Per-provider spend ledger, UTC calendar months."""

    def __init__(self, path: Path | None = None) -> None:
        self._conn = connect(path or get_settings().db_path("spend.sqlite"))
        self._conn.executescript(SCHEMA)

    def month_total(self, provider: str, month: str | None = None) -> float:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(usd), 0) AS t FROM spend WHERE provider=? AND month=?",
            (provider, month or current_month()),
        ).fetchone()
        return float(row["t"])

    def remaining(self, provider: str, cap_usd: float) -> float:
        return max(0.0, cap_usd - self.month_total(provider))

    def reserve(self, provider: str, job_id: str, est_usd: float, cap_usd: float, note: str = "") -> bool:
        """Reserve ``est_usd`` for ``job_id``. Returns False if this job was already reserved.

        Raises :class:`CapExceeded` if the reservation would exceed ``cap_usd`` this month.
        """
        if est_usd < 0:
            raise ValueError("estimate must be non-negative")
        existing = self._conn.execute("SELECT 1 FROM spend WHERE job_id=?", (job_id,)).fetchone()
        if existing:
            return False
        total = self.month_total(provider)
        if total + est_usd > cap_usd:
            raise CapExceeded(
                f"{provider}: ${total:.2f} used + ${est_usd:.2f} estimated exceeds the "
                f"${cap_usd:.2f} monthly cap"
            )
        self._conn.execute(
            "INSERT INTO spend(job_id, provider, month, usd, note, created_at) VALUES (?,?,?,?,?,?)",
            (job_id, provider, current_month(), est_usd, note, time.time()),
        )
        return True

    def settle(self, job_id: str, actual_usd: float) -> None:
        """Replace a job's estimate with its real cost."""
        self._conn.execute(
            "UPDATE spend SET usd=?, settled=1 WHERE job_id=?", (max(0.0, actual_usd), job_id)
        )

    def release(self, job_id: str) -> None:
        """Drop a reservation for a job that never ran (failed before starting)."""
        self._conn.execute("DELETE FROM spend WHERE job_id=? AND settled=0", (job_id,))

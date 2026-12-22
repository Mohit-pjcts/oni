"""Pruning old background-job Threads (memory passes, briefs, automation runs) and their traces.

Every background run is a Thread with a full trace, and the memory pass alone starts many a day, so ``threads.sqlite`` and
``traces.sqlite`` grow with things nobody rereads. This deletes the finished ones after ``ONI_JOB_RETENTION_DAYS`` days.

It is OFF unless that is set, because it deletes from Mohit's real store. Conversations (``chat`` and ``space`` Threads),
running Threads, and the brief and automation history tables are never touched. To see what it would delete:

    python -m oni.retention --dry-run [--days 30]

That opens the stores read-only and prints counts, nothing else.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from oni.config import Settings, get_settings
from oni.threads import ThreadStore
from oni.trace_store import TraceStore

log = logging.getLogger(__name__)

KINDS = ("sweep", "brief", "automation")
BATCH = 50  # Threads per step, so a large backlog never holds the databases for long
DAY = 86_400.0


class Retention:
    def __init__(self, threads: ThreadStore, trace: TraceStore, active: Callable[[], list[str]], days: float,
                 clock: Callable[[], float] = time.time) -> None:
        self.threads, self.trace, self.active, self.days, self.clock = threads, trace, active, days, clock

    async def run(self) -> int:
        """The daily job. Returns how many Threads were deleted."""
        if self.days <= 0:
            return 0
        before = self.clock() - self.days * DAY
        old = await asyncio.to_thread(self.threads.old_jobs, KINDS, before)
        deleted = 0
        for i in range(0, len(old), BATCH):
            running = set(self.active())
            batch = [tid for tid in old[i:i + BATCH] if tid not in running]
            if batch:
                deleted += await asyncio.to_thread(self._delete, batch, before)
        if deleted:
            log.info("retention: deleted %d background-job threads older than %g days", deleted, self.days)
        return deleted

    def _delete(self, batch: list[str], before: float) -> int:
        self.trace.delete_threads(batch)  # first: a crash in between leaves the Thread, and the next run finishes the job
        return self.threads.delete_jobs(batch, KINDS, before)


def dry_run(settings: Settings, days: float, now: float | None = None) -> str:
    """What a run would delete, as counts. Opens both stores read-only and creates nothing."""
    before = (time.time() if now is None else now) - days * DAY
    marks = ",".join("?" * len(KINDS))

    def read(name: str, sql: str, params: tuple = ()) -> list[tuple]:
        path = Path(settings.data_dir) / name
        if not path.exists():
            return []
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    old = read("threads.sqlite", f"SELECT id, kind FROM threads WHERE kind IN ({marks}) AND updated_at<?", (*KINDS, before))
    events = dict(read("traces.sqlite", "SELECT thread_id, COUNT(*) FROM trace_events GROUP BY thread_id"))
    lines = [f"Older than {days:g} days:"]
    for kind in KINDS:
        ids = [tid for tid, k in old if k == kind]
        lines.append(f"  {kind}: {len(ids)} threads, {sum(events.get(tid, 0) for tid in ids)} trace events")
    kept = read("threads.sqlite", "SELECT COUNT(*) FROM threads")
    lines.append(f"  kept: {(kept[0][0] if kept else 0) - len(old)} threads")
    on = settings.job_retention_days
    lines.append(f"Automatic deletion is {f'ON after {on:g} days' if on else 'OFF (ONI_JOB_RETENTION_DAYS is not set)'}. Nothing was deleted.")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m oni.retention", description="Show what background-job retention would delete.")
    parser.add_argument("--dry-run", action="store_true", required=True, help="count only; the running server does the deleting")
    parser.add_argument("--days", type=float, help="age to count (default: ONI_JOB_RETENTION_DAYS, else 30)")
    args = parser.parse_args()
    settings = get_settings()
    print(dry_run(settings, args.days if args.days is not None else settings.job_retention_days or 30.0))


if __name__ == "__main__":
    main()

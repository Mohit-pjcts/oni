"""Tiny in-process daily scheduler for background jobs (memory review, the proactive brief).

Why not cron/launchd: the jobs need the live backend's stores, usage tracker and engine, and they must
yield to interactive use. A job that returns ``deferred`` is retried hourly until it runs, so a busy
window delays it instead of skipping the day. Times are HKT (Mohit's timezone).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)
HKT = timezone(timedelta(hours=8))
RETRY_SECONDS = 3600


def seconds_until(hour: int, now: datetime | None = None) -> float:
    """Seconds from ``now`` until the next ``hour``:00 HKT (strictly in the future)."""
    now = (now or datetime.now(HKT)).astimezone(HKT)
    nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


async def daily(hour: int, name: str, job: Callable[[], Awaitable[object]],
                sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, max_runs: int | None = None) -> None:
    """Run ``job`` every day at ``hour`` HKT; retry hourly while it reports ``deferred``."""
    runs = 0
    while max_runs is None or runs < max_runs:
        await sleep(seconds_until(hour))
        while True:
            try:
                result = await job()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("daily job %s crashed", name)
                break
            if not getattr(result, "deferred", False):
                break
            log.info("daily job %s deferred (usage busy); retrying in %ds", name, RETRY_SECONDS)
            await sleep(RETRY_SECONDS)
        runs += 1


async def ticker(name: str, job: Callable[[], Awaitable[object]], every: float = 60.0,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, max_ticks: int | None = None) -> None:
    """Call ``job`` every ``every`` seconds forever; a crash is logged and the loop continues."""
    ticks = 0
    while max_ticks is None or ticks < max_ticks:
        try:
            await job()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("ticker job %s crashed", name)
        ticks += 1
        await sleep(every)

"""Retention deletes only old, finished background jobs, and only when it is switched on."""

from __future__ import annotations

import sqlite3
import time

import pytest

from oni.brief import BriefService
from oni.config import get_settings
from oni.events import Event
from oni.retention import BATCH, KINDS, Retention, dry_run
from oni.threads import ThreadStore
from oni.trace_store import TraceStore


@pytest.fixture
def stores():
    return ThreadStore(), TraceStore()


def add(threads, trace, kind, days_old, n=1):
    ids = []
    for _ in range(n):
        t = threads.create(kind, kind=kind)
        threads.append(t.id, "user", "x")
        trace.record(f"turn-{t.id}", t.id, Event("tool_use", {"name": "search_vault"}))
        threads._conn.execute("UPDATE threads SET updated_at=? WHERE id=?", (time.time() - days_old * 86400, t.id))
        ids.append(t.id)
    return ids


def left(threads) -> set[str]:
    return {t.id for t in threads.list(limit=10_000)}


async def test_it_prunes_old_jobs_with_their_traces_and_nothing_else(stores) -> None:
    threads, trace = stores
    old = [tid for kind in KINDS for tid in add(threads, trace, kind, 40, n=BATCH)]
    running = add(threads, trace, "sweep", 40)
    keep = running + add(threads, trace, "sweep", 5) + add(threads, trace, "chat", 400) + add(threads, trace, "space", 400)
    brief = BriefService(threads, None, None, notifier=object())
    brief._db.execute("INSERT INTO brief_history(created_at, day, text, sig, delivered, thread_id) VALUES (1,'2026-01-01','t','s',1,?)", (old[0],))
    assert await Retention(threads, trace, lambda: running, 30).run() == len(old)
    assert left(threads) == set(keep)
    assert {r["thread_id"] for r in trace._db.execute("SELECT DISTINCT thread_id FROM trace_events").fetchall()} == set(keep)
    assert threads.messages(old[0]) == [] and len(threads.messages(keep[-1])) == 1 and len(brief.history()) == 1


@pytest.mark.parametrize("value", [None, "", "0", "-3", "soon", "nan", "inf", "0.2"])
async def test_it_is_off_unless_a_real_number_of_days_is_set(stores, monkeypatch, value) -> None:
    threads, trace = stores
    add(threads, trace, "sweep", 4000)
    monkeypatch.delenv("ONI_JOB_RETENTION_DAYS", raising=False)
    if value is not None:
        monkeypatch.setenv("ONI_JOB_RETENTION_DAYS", value)
    assert await Retention(threads, trace, list, get_settings().job_retention_days).run() == 0 and len(left(threads)) == 1


def test_a_conversation_id_passed_by_mistake_is_not_deleted(stores) -> None:
    threads, trace = stores
    [chat] = add(threads, trace, "chat", 400)
    assert threads.delete_jobs([chat], KINDS, time.time()) == 0 and left(threads) == {chat}


def test_dry_run_counts_and_changes_nothing(stores, tmp_path) -> None:
    threads, trace = stores
    add(threads, trace, "sweep", 40, n=3)
    add(threads, trace, "brief", 2)
    before = sorted(p.name for p in get_settings().data_dir.iterdir())
    out = dry_run(get_settings(), 30)
    assert "sweep: 3 threads, 3 trace events" in out and "brief: 0 threads" in out and "kept: 1 threads" in out and "OFF" in out
    assert len(left(threads)) == 4 and sorted(p.name for p in get_settings().data_dir.iterdir()) == before


def test_dry_run_on_a_missing_store_creates_nothing(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ONI_DATA_DIR", str(tmp_path / "none"))
    assert "sweep: 0 threads" in dry_run(get_settings(), 30) and not (tmp_path / "none").exists()


def test_a_recent_job_passed_by_mistake_is_not_deleted(stores) -> None:
    threads, trace = stores
    [job] = add(threads, trace, "sweep", 5)
    assert threads.delete_jobs([job], KINDS, time.time() - 30 * 86400) == 0 and left(threads) == {job}


def test_dry_run_cannot_write(stores, monkeypatch) -> None:
    add(*stores, "sweep", 40)
    real, opened = sqlite3.connect, []

    def connect(*args, **kw):
        conn = real(*args, **kw)
        try:
            conn.execute("CREATE TABLE sneaky (x)")
            opened.append("writable")
        except sqlite3.OperationalError as exc:
            opened.append(str(exc))
        return conn

    monkeypatch.setattr("oni.retention.sqlite3.connect", connect)
    dry_run(get_settings(), 30)
    assert opened and all("readonly" in o for o in opened)

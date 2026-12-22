"""Writes the invented world through Oni's real stores, always the same for the same moment."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import random
import uuid
import wave
import zlib
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import numpy as np

from demo.fakes import demo_use
from demo.steps import Script, call_ids, events_of, full
from demo.turns import BY_CODEX, HISTORY, SIGNED_OUT
from demo.world import (
    ALERTS,
    AUTOMATIONS,
    BOARD,
    BRIEFS,
    DAY,
    DIARY,
    HKT,
    HOUR,
    LOOSE_NOTES,
    MEDIA,
    MINUTE,
    SPACES,
    pairs,
)


@contextlib.contextmanager
def at(ts: float, rng: random.Random) -> Iterator[None]:
    """Run store code as if it were ``ts``, with repeatable ids, so seeding goes through the real store methods."""
    moment = datetime.fromtimestamp(ts, HKT)

    class Then(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

    class Day(date):
        @classmethod
        def today(cls):
            return moment.date()

    with mock.patch("time.time", lambda: ts), mock.patch("uuid.uuid4", lambda: uuid.UUID(int=rng.getrandbits(128), version=4)), \
            mock.patch("oni.media.datetime", Then), mock.patch("oni.board.datetime", Then), mock.patch("oni.diary_store.date", Day):
        yield


def seed_vault(vault: Path, files_root: Path, now: float, rng: random.Random) -> None:
    """The home notes, about 100 linked notes, Working Logs and the Oni housekeeping notes."""
    today = datetime.fromtimestamp(now, HKT).date()
    every = [t for s in SPACES for t, _ in pairs(s.notes)]

    def put(rel: str, text: str) -> None:
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def body(titles: list[str], i: int, home: str | None) -> str:
        near = {titles[i - 1]} | set(rng.sample(titles, min(2, len(titles))))
        links = sorted(near - {titles[i]}) + ([rng.choice(every)] if rng.random() < 0.3 else [])
        return " ".join(f"[[{t}]]" for t in dict.fromkeys(([home] if home else []) + links) if t != titles[i])

    for s in SPACES:
        notes = pairs(s.notes)
        titles = [t for t, _ in notes]
        front = {"space": s.id, "space_aliases": s.aliases, "space_description": s.description, "space_files": str(files_root / s.id)}
        head = "\n".join(["---", "type: space", *(f"{k}: {json.dumps(v)}" for k, v in front.items()), f"space_status: {s.status}", "---"])
        put(f"{s.folder}/{s.id}.md", f"{head}\n\n# {s.id}\n\n{s.description}\n\n## Notes\n\n" + "\n".join(f"- [[{t}]]" for t in titles) + "\n")
        for i, (title, sentence) in enumerate(notes):
            created = today - timedelta(days=rng.randint(9, 80))
            put(f"{s.folder}/{title}.md", f"---\noni: true\ncreated: {created}\n---\n\n# {title}\n\n{sentence}\n\nSee also: {body(titles, i, s.id)}\n")
        if s.status == "active":
            put(f"{s.folder}/{s.id} — Working Log.md", f"---\noni: true\ntype: working-log\nupdated: {today}\n---\n\n# {s.id} — Working Log\n\n"
                f"Oni's running notes for this Space. Home note: [[{s.id}]].\n\n## Now\n\n- Working on [[{titles[-1]}]]\n- Open: [[{titles[0]}]]\n\n## Log\n\n"
                f"- {today - timedelta(days=1)}: went through {titles[0].lower()} and agreed the next step.\n")
    for folder, block in LOOSE_NOTES.items():
        notes = pairs(block)
        for i, (title, sentence) in enumerate(notes):
            tail = body([t for t, _ in notes], i, None) + " " + " ".join(f"[[{t}]]" for t in rng.sample(every, 2))
            put(f"{folder}/{title}.md", f"# {title}\n\n{sentence}\n\n{tail}\n")
    put("Oni — Trusted Sources.md", "# Oni — Trusted Sources\n\n## Sites\n- tides.example.org\n- weather.example.org\n\n## Email senders\n- *@university.example.edu\n")
    put("Inbox.md", "---\noni: true\n---\n\n# Inbox\n\n- Kofi knows someone with a boat (from chat)\n- Library closes at 20:00 on Fridays\n")
    put("Write-back Log.md", f"---\noni: true\n---\n\n# Write-back Log\n\n- {today}: updated [[Long Run Log]]\n- {today - timedelta(days=2)}: updated [[Application Tracker]]\n")


BIG_FIRST = ("Tidal", "Copper", "Quiet", "Northern", "Paper", "Glass", "Slow", "Winter", "Salt", "Second", "Hollow", "Amber", "Folding", "Distant", "Loose", "Early")
BIG_SECOND = ("harbour", "lens", "ledger", "engine", "garden", "signal", "archive", "bridge", "kiln", "survey", "current", "syllabus", "recipe", "chorus", "relay", "orchard")
BIG_FOLDERS = ("Areas", "Projects", "Library", "Courses", "Archive")


def grow_vault(vault: Path, total: int, rng: random.Random) -> None:
    """Pad the Vault to ``total`` invented notes in about 40 folders, to see how the map copes with a real one. Folder
    sizes are uneven and links mostly stay in the folder, the way people file things."""
    have = sum(1 for _ in vault.rglob("*.md"))
    folders = [f"{BIG_FOLDERS[i % 5]}/{BIG_FIRST[i % 16]} {BIG_SECOND[(i * 5 + i // 16) % 16]}" for i in range(22)]
    weights = [1 / (i + 2) ** 0.6 for i in range(len(folders))]
    names: dict[str, list[str]] = {f: [] for f in folders}
    for i in range(max(0, total - have)):
        folder = rng.choices(folders, weights)[0]
        title = f"{rng.choice(BIG_FIRST)} {rng.choice(BIG_SECOND)} {i + 1}"
        near = rng.sample(names[folder][-40:], min(len(names[folder]), rng.choice((1, 1, 2, 3))))
        far = [rng.choice(rng.choice([n for n in names.values() if n]))] if i > 50 and rng.random() < 0.12 else []
        path = vault / folder / f"{title}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {title}\n\nAn invented note.\n\n" + " ".join(f"[[{t}]]" for t in near + far) + "\n", encoding="utf-8")
        names[folder].append(title)


def seed_calendar(vault: Path, now: float) -> None:
    """A term around ``now`` in the three note shapes the Calendar tab parses, plus a few added events."""
    from oni import calendar_store

    today = datetime.fromtimestamp(now, HKT).date()
    monday = today - timedelta(days=today.weekday())

    def day(d: date, weekday: bool = True) -> str:
        return f"{d:%a} {d.day} {d:%b %Y}" if weekday else f"{d.day} {d:%b %Y}"

    def table(columns: list[str], rows: list[list[str]]) -> str:
        return "\n".join("| " + " | ".join(r) + " |" for r in [columns, ["---"] * len(columns), *rows])

    first, last, off = monday - timedelta(weeks=8), monday + timedelta(weeks=5), monday - timedelta(weeks=3)
    weekly = ["Course code", "Course (calendar title)", "Day", "Time (HKT)", "Room", "First date", "Last date", "Excluded weekly dates"]

    def session(code: str, title: str, weekday: int, hours: str, room: str) -> list[str]:
        gap = timedelta(days=weekday)
        return [code, title, f"{first + gap:%a}", hours, room, day(first + gap), day(last + gap), day(off + gap)]

    folder = vault / "Calendar"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Semester 1 — Class Timetable.md").write_text("# Class Timetable\n\n" + table(weekly, [
        session("OCEN2104", "Coastal Engineering", 0, "09:30–11:20", "Hall 3"), session("STAT2310", "Applied Probability", 0, "13:30–14:20", "R 204"),
        session("DSGN1150", "Design Studio", 1, "10:00–12:50", "Studio 1"), session("LING1207", "Language and Mind", 2, "14:30–16:20", "R 117"),
        session("STAT2310", "Applied Probability", 3, "09:30–11:20", "R 204"), session("OCEN2104", "Coastal Engineering", 4, "11:30–12:20", "Hall 3")]) + "\n")
    (folder / "Semester 1 — Tutorials.md").write_text("# Tutorials\n\n" + table([*weekly, "Kind"], [
        [*session("OCEN2104", "Wave lab", 1, "14:00–15:50", "Room B2"), "tutorial"], [*session("LING1207", "Seminar", 4, "TBC", "—"), "tutorial"]]) + "\n")
    due = [(-9, "STAT2310", "Problem sheet 6", "5%"), (-2, "STAT2310", "Problem sheet 7", "5%"), (0, "DSGN1150", "Studio crit two (bring both hinges)", "10%"),
           (2, "LING1207", "Essay two draft; 1,500 words with sources", "15%"), (4, "STAT2310", "Quiz 2", "10%"), (8, "OCEN2104", "Group report: site data and overtopping check", "25%"),
           (12, "LING1207", "Essay two final", "20%"), (27, "STAT2310", "Final exam", "50%")]
    rows = [[day(today + timedelta(days=d)) + (", 23:59" if "exam" not in t and "Quiz" not in t else ", 14:00"), c, t, w] for d, c, t, w in due]
    rows.append([f"{day(today + timedelta(days=16))} – {day(today + timedelta(days=20))}", "—", "Revision week", ""])
    (folder / "Semester 1 — Deadlines.md").write_text("# Deadlines\n\n" + table(["Date", "Course", "Item", "Weight"], rows)
                                                      + "\n\n## Items with no date in the materials\n\n- DSGN1150: portfolio hand-in\n- OCEN2104: field trip\n")
    calendar_store.add_events([
        {"title": "Harbour test", "date": (today + timedelta(days=(5 - today.weekday()) % 7)).isoformat(), "kind": "study", "course": "Kelpie", "start_time": "08:30", "end_time": "10:00", "location": "Pier 4"},
        {"title": "Essay two, section three", "date": today.isoformat(), "kind": "study", "course": "LING1207", "start_time": "16:00", "end_time": "18:00"},
        {"title": "Long run", "date": (today + timedelta(days=1)).isoformat(), "kind": "study", "course": "", "start_time": "07:00", "end_time": "09:30"},
    ])


def clock(now: float, when: float) -> float:
    """``HISTORY``'s time column: negative is minutes ago; ``3.25`` is three days ago, a quarter into the 08:00-22:00 day."""
    if when < 0:
        return now + when * MINUTE
    midnight = datetime.fromtimestamp(now, HKT).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return midnight - int(when) * DAY + (8 + 14 * (when % 1)) * HOUR


def seed_stream(threads: Any, trace: Any, now: float, rng: random.Random, history: list[tuple[float, str, str, str, Script]]) -> None:
    """The Stream's past: messages, replies and full traces, written in time order through the real stores."""
    from oni.events import Event
    from oni.stream import cut_off_reply

    ids = call_ids(rng)
    for when, channel, space, text, script in sorted(history, key=lambda h: clock(now, h[0])):
        ts = clock(now, when)
        with at(ts, rng):
            session = threads.session_for(space)
            turn = trace.new_turn_id()
            mid = threads.append(session.id, "user", text, channel=channel, turn_id=turn)
            trace.record_prompt(turn, session.id, text)
        trace.record(turn, session.id, Event("turn_started", {"thread_id": session.id, "engine": "claude", "model": "sonnet"}, ts))
        failed = False
        for gap, kind, data in events_of(script, ids):
            ts += gap
            trace.record(turn, session.id, Event(kind, data, ts))
            failed = failed or kind == "error"
            if kind == "taint" and clock(now, when) > now - DAY:  # old sessions rolled over since; today's stay tainted
                threads.add_taint(session.id, data["reason"])
        ts += 1.4
        cut = script.state == "interrupted"
        reply = cut_off_reply(True, [full(s.data["name"]) for s in script.steps if s.kind == "call"]) if cut else script.reply
        with at(ts, rng):
            threads.finish_message(mid, "failed" if failed else script.state)
            if reply and not failed:
                threads.append(session.id, "assistant", reply, engine=script.engine, channel=channel, turn_id=turn, reply_to=mid)
            threads.set_session(session.id, "claude", f"demo-{session.id}")
            threads.set_context_tokens(session.id, 31_000 + rng.randint(500, 9_000))
        if cut:
            continue  # the server went away, so the trace just stops
        trace.record(turn, session.id, Event("result", {"text": script.reply, "session_id": "demo", "is_error": failed, "cost_usd": 0.0, "turns": 1}, ts))


def picture(style: str, seed: int, width: int = 640, height: int = 400) -> bytes:
    """A small PNG drawn with numpy (the repo has no imaging library, and generated art would need a provider)."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width] / height
    if style == "contour":
        field_ = sum(np.sin(x * a + b) * np.cos(y * c + b) for a, b, c in rng.uniform(1.5, 6, (4, 3)))
        lines = (np.abs((field_ * 5) % 1 - 0.5) < 0.06)[..., None]
        base = np.array([18, 42, 74]) + (field_[..., None] * 9)
        rgb = np.where(lines, np.array([232, 220, 190]), base)
    elif style == "dusk":
        ridge = 0.62 + 0.10 * np.sin(x * 4 + rng.uniform(0, 6)) + 0.03 * np.sin(x * 17)
        sky = np.array([38, 34, 66]) * (1 - y[..., None]) + np.array([236, 148, 92]) * y[..., None]
        sun = np.exp(-(((x - 1.05) ** 2 + (y - 0.52) ** 2) * 60))[..., None] * np.array([120, 90, 40])
        rgb = np.where((y > ridge)[..., None], np.array([22, 24, 40]), sky + sun)
    elif style == "waves":
        a, b = np.hypot(x - 0.4, y - 0.5), np.hypot(x - 1.2, y - 0.5)
        mix = ((np.sin(a * 60) + np.sin(b * 60)) / 4 + 0.5)[..., None]
        rgb = np.array([244, 238, 226]) * mix + np.array([30, 92, 120]) * (1 - mix)
    else:
        grid = ((x * 20 % 1 < 0.05) | (y * 20 % 1 < 0.05))[..., None]
        shape = (np.abs(x - 0.8) + np.abs(y - 0.5) * (1 + 0.3 * np.sin(x * 9)) < 0.34)[..., None]
        rgb = np.where(shape, np.array([214, 96, 70]), np.where(grid, np.array([176, 196, 206]), np.array([238, 242, 240])))
    pixels = np.clip(rgb + rng.normal(0, 3, (height, width, 1)), 0, 255).astype(np.uint8)
    raw = b"".join(b"\0" + row.tobytes() for row in pixels)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + tag + data + zlib.crc32(tag + data).to_bytes(4, "big")

    header = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def tone(seconds: float = 6.0, rate: int = 16_000) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    signal = 0.25 * (np.sin(2 * math.pi * 82 * t) + np.sin(2 * math.pi * 83.5 * t)) * np.minimum(1, np.minimum(t, seconds - t) * 2)
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((signal * 32767).astype("<i2").tobytes())
    return out.getvalue()


def seed_media(media_dir: Path, files_root: Path, now: float, rng: random.Random) -> None:
    from oni.media import SPACE_MEDIA, MediaLibrary

    library = MediaLibrary(media_dir)
    for i, (days, kind, style, label, engine, cost, space) in enumerate(MEDIA):
        ts = now - days * DAY - (i + 1) * 40 * MINUTE
        token = SPACE_MEDIA.set((space, files_root / space / "Oni" / "media") if space else None)
        try:
            with at(ts, rng):
                data = picture(style, i) if kind == "image" else tone()
                item = library.save_bytes(kind, label, "png" if kind == "image" else "wav", data, prompt=label, engine=engine, cost_usd=cost)
        finally:
            SPACE_MEDIA.reset(token)
        for path in (item.path, item.path.with_name(item.path.name + ".json")):  # the Media tab sorts by file time
            os.utime(path, (ts, ts))


def seed_stage(runs: Path, now: float) -> None:
    """One Backstage run and one Onstage answer, matching the two turns in ``HISTORY`` that mention them."""
    iso = lambda ts: datetime.fromtimestamp(ts, ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")
    start = clock(now, 1.31)
    task = {"id": "t1", "agent": "jev", "app": "Numbers", "goal": "Export the Kelpie bill of materials as PDF", "status": "planned"}
    done = {**task, "status": "done", "answer": "Exported Kelpie parts.pdf", "seconds": 16.2, "steps": 3, "cost": {"decisionsUsd": 0.004, "helperUsd": 0.001}, "llmCalls": []}
    acts = [("press", "File"), ("press", "Export To, PDF"), ("press", "Save")]
    lines = [{"type": "run_start", "runId": "run-demo-0001", "t": iso(start), "command": task["goal"], "brain": "fast", "source": "api", "tasks": [task]},
             *({"type": "step", "runId": "run-demo-0001", "t": iso(start + 5 * i), "taskId": "t1", "agent": "jev", "step": i, "acted": f'{verb} "{what}"',
                "items": [{"i": 0, "text": what, "role": "button"}], "decision": {"kind": verb, "item": 0, "kindConf": 0.97, "ms": 310},
                "results": [{"ok": True, "channel": "ax", "ms": 42}], "ms": {"observe": 180, "decide": 310, "act": 42}} for i, (verb, what) in enumerate(acts, 1)),
             {"type": "task_end", "runId": "run-demo-0001", "t": iso(start + 16), "task": done},
             {"type": "run_end", "runId": "run-demo-0001", "t": iso(start + 17), "tasks": [done], "totals": {
                 "tasks": 1, "done": 1, "failed": 0, "seconds": 16.2, "decisionsUsd": 0.004, "helperUsd": 0.001, "decisions": 3, "actions": 3, "medianDecideMs": 310}}]
    (runs / "run-demo-0001").mkdir(parents=True, exist_ok=True)
    (runs / "run-demo-0001" / "steps.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (runs / "explain-journal.jsonl").write_text(json.dumps({
        "t": iso(clock(now, 1.25) + 3), "question": "What does this error on my screen mean?", "app": "Terminal", "window": "flash.sh", "model": "sonnet",
        "steps": [{"say": "This line says the serial port is busy.", "shapes": 1}, {"say": "The monitor window is holding it. Close it and flash again.", "shapes": 2}],
        "usd": 0.0, "ms": 4100, "captureMs": 220, "controls": 38}) + "\n")


def seed_jobs(settings: Any, now: float, rng: random.Random, scenario: str) -> None:
    """Automations with runs, brief and alert history, scheduled tasks and the RunPod ledger."""
    from oni.alerts import AlertService
    from oni.automations import AutomationStore
    from oni.jobs import JobResult
    from oni.scheduled_tasks import TaskStore
    from oni.spend import Ledger

    store = AutomationStore()
    for i, (name, goal, hour, approved, enabled, runs) in enumerate(AUTOMATIONS):
        with at(now - (30 - i) * DAY, rng):
            automation = store.create(name, goal, hour, approved)
        store.set_enabled(automation.id, enabled)
        for days, status, summary, calls in runs:
            ts = clock(now, days) + 11.05 * HOUR
            result = JobResult(status, text=summary if status == "done" else "", error=None if status == "done" else summary, thread_id=f"job-{i}-{days}", tool_calls=calls)
            with at(ts, rng):
                store.record(automation.id, result, datetime.fromtimestamp(ts, HKT))

    from oni.brief import SCHEMA as BRIEF_SCHEMA
    from oni.db import connect

    brief = connect(settings.db_path("brief.sqlite"))
    brief.executescript(BRIEF_SCHEMA)
    brief.execute("UPDATE brief_settings SET enabled=1, hour=8 WHERE id=1")
    entries = list(BRIEFS)
    if scenario == "error":
        entries = [*BRIEFS[:3], *((d, "", False, "failed: OAuth token has expired") for d in (1, 0))]
    for days, text, delivered, note in entries:
        ts = min(clock(now, days) + 4 * MINUTE, now - 5 * MINUTE)
        brief.execute("INSERT INTO brief_history(created_at, day, text, sig, delivered, note) VALUES (?,?,?,?,?,?)",
                      (ts, datetime.fromtimestamp(ts, HKT).date().isoformat(), text, hashlib.sha1(text.encode()).hexdigest(), int(delivered), note))

    alerts = AlertService()
    alerts.update(enabled=True)
    for hours, text, delivered, note in ALERTS:
        alerts._db.execute("INSERT INTO alert_history(created_at, text, delivered, note) VALUES (?,?,?,?)", (now - hours * HOUR, text, int(delivered), note))

    tasks = TaskStore()
    for days, prompt, repeat, space, status, last, note in (
            (-0.4, "Text me the slack water times", "daily", "Kelpie", "pending", "done", ""),
            (-0.6, "Check for new replies from the port authority", "weekdays", "Internships", "pending", "failed", "the inbox did not answer"),
            (-2.2, "Remind me to print the formula sheet", "", "STAT2310", "pending", None, ""),
            (3.1, "Remind me to call the letting agent, and list the questions", "", None, "done", "done", ""),
            (2.6, "Send me the packing list", "", "Lisbon Trip", "missed", "missed", "34 min late: Oni was not running"),
            (1.8, "Post the episode 4 teaser", "", "Night Radio", "cancelled", "cancelled", "Mohit stopped it")):
        when = now - days * DAY
        with at(when - 2 * DAY, rng):
            task = tasks.add(prompt, datetime.fromtimestamp(when, HKT), repeat, space, now=when - 2 * DAY)
        ran = None if last is None else when if status != "pending" else when - DAY
        tasks._db.execute("UPDATE scheduled_tasks SET status=?, last_status=?, note=?, last_run=? WHERE id=?", (status, last, note, ran, task.id))

    ledger = Ledger(settings.db_path("spend.sqlite"))
    for job, usd, note in (("demo-1", 1.86, "voice clone fine-tune"), ("demo-2", 0.92, "cover art batch"), ("demo-3", 3.41, "seabed upscale")):
        with at(now, rng):
            ledger.reserve("runpod", job, usd, 20.0, note)
        ledger.settle(job, usd)


def seed_tokens(settings: Any, now: float) -> None:
    """A week of what used the limits: the seeded conversations, and the work done without Mohit."""
    from oni.token_log import TokenLog

    rng, at_ = random.Random(41), [now]
    store = TokenLog(settings.db_path("tokens.sqlite"), clock=lambda: at_[0])
    kinds = {"dashboard": "chat", "cli": "terminal"}
    for when, channel, space, _, script in HISTORY:
        at_[0] = clock(now, when)
        store.add(kinds.get(channel, channel), "claude", demo_use(rng, size=1 + len(script.steps) / 6), None, space)
    for day in range(7):
        at_[0] = clock(now, day)
        store.add("brief", "claude", demo_use(rng, "claude-haiku-demo"))
        for kind, runs in (("sweep", 9), ("working_log", 2), ("filing", 3), ("automation", 1)):
            for _ in range(runs):
                store.add(kind, "claude", demo_use(rng, "claude-haiku-demo", 0.4))


def seed(settings: Any, threads: Any, trace: Any, now: float, scenario: str) -> None:
    """Fill every store for ``scenario``. A new store gets one more function here."""
    rng = random.Random(20)
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    if scenario == "empty":
        return
    from oni import diary_store
    from oni.board import Board
    from oni.router import SpaceRouter
    from oni.spaces import SpaceRegistry

    files_root = settings.vault_dir.parent / "Spaces"
    seed_vault(settings.vault_dir, files_root, now, rng)
    seed_calendar(settings.vault_dir, now)
    today = datetime.fromtimestamp(now, HKT).date()
    for i, text in enumerate(DIARY):
        with at(now - i * DAY, rng):
            diary_store.write_diary_entry(text, today - timedelta(days=i))
    board = Board(settings.db_path("board.sqlite"))
    for i, (column, priority, title, description, space) in enumerate(BOARD):
        with at(now - (len(BOARD) - i) * 7 * HOUR, rng):
            board.create(title, column, priority, description, space)
    seed_media(settings.media_dir, files_root, now, rng)
    seed_stage(Path(os.environ["STAGE_RUNS_DIR"]), now)
    seed_jobs(settings, now, rng, scenario)
    seed_tokens(settings, now)
    old = [(41.2, "dashboard", "Sourdough", "Why did the last loaf come out flat?", Script([], "The kitchen was at 17 degrees, so the dough was under-proofed. Give it three more hours."))]
    unsourced = {"error": SIGNED_OUT, "codex": BY_CODEX, "neither": BY_CODEX}.get(scenario)
    late = [(-3, "dashboard", "LING1207", "Check section three for missing sources", unsourced)] if unsourced else []
    quiet = [h for h in HISTORY if h[2] != "Sourdough"]  # so Sourdough is a stale Space and gets the archive offer
    seed_stream(threads, trace, now, rng, old + quiet + late)
    router = SpaceRouter(SpaceRegistry(settings.vault_dir), threads, settings.db_path("router.sqlite"))
    for space, text in (("Kelpie", "is the o-ring here yet"), ("LING1207", "make my argument sharper"), ("Ridge 50", "log a run")):
        with at(now - 3 * DAY, rng):
            router.learn(text, space, "correction")

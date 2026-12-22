"""Is Oni working? One page of numbers from its own stores, to compare before and after a change.

    python -m evals.scorecard                                              # all time
    python -m evals.scorecard --since 2026-12-14 --until 2026-12-18 --json
    python -m evals.scorecard --exclude 2026-12-19..2026-12-21             # leave an outage out

Strictly read-only (SQLite ``mode=ro``) and aggregates only: prompts, replies, tool inputs and Space names are never
printed, so the output is safe to paste. Dates are whole Hong Kong days, both ends included.

The stores' own words are not trusted where they are known to lie:

- a scheduled task counts as completed only if the turn it submitted finished without error (the first version of
  ``scheduled_tasks.py`` wrote ``done`` at submission);
- a tool result that is "ok" but whose text is an error counts as a failed call (``returned_an_error``);
- time to first text looks at successful turns only (a failed turn's error message used to be traced as ``text``);
- ``cost_usd`` is a running total for the engine session, so a turn costs the increase since the session's last turn.

Columns and statuses are looked up, not assumed, so older and newer databases both work.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from oni.config import get_settings
from oni.scheduler import HKT

JOB_KINDS = ("sweep", "brief", "automation")
# A call refused because its arguments were wrong: pydantic (oni-tools), the CLI, an upstream MCP server, the send check
# in oni.policy, or read_vault_note called without a note.
BAD_ARGS = re.compile(r"\d+ validation errors? for |InputValidationError|Input validation error|needs the arguments |Error: pass the note")
# oni-tools return errors as data, so the call itself is "ok" and only its text says that it failed.
ERROR_TEXT = re.compile(r"""^(?:\[\{'type': 'text', 'text': ['"])?(?:\{"result":\s*")?Error\b""")
DENIED = re.compile(r"declined this action|Nobody answered the approval request|Mohit stopped this turn|not available to this background job|has no web access|Do not run subagents in the background")
UNKNOWN_TOOL = re.compile(r"No such tool available")
TASK_ID = re.compile(r"\[Scheduled task (\w+),")  # scheduled_tasks.framed()
NOT_COUNTED = ("stopped", "running")  # neither a success nor a failure
Window = Callable[[float], bool]


# ---- reading -------------------------------------------------------------------------------------


def read(data_dir: Path, name: str, table: str, columns: str = "*") -> list[dict[str, Any]]:
    """Every row of a table, or nothing if the store or table does not exist yet."""
    path = data_dir / name
    if not path.exists():
        return []
    # Without a -wal file nothing has the store open, and a plain mode=ro would create one: read it as immutable.
    live = path.with_name(name + "-wal").exists()
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro{'' if live else '&immutable=1'}", uri=True, timeout=30)
    try:
        conn.row_factory = sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            return []
        return [dict(r) for r in conn.execute(f"SELECT {columns} FROM {table} ORDER BY rowid")]
    finally:
        conn.close()


def make_window(since: date | None = None, until: date | None = None, exclude: Iterable[tuple[date, date]] = ()) -> Window:
    def start(d: date) -> float:
        return datetime.combine(d, time(), HKT).timestamp()

    lo = start(since) if since else float("-inf")
    hi = start(until + timedelta(days=1)) if until else float("inf")
    gaps = [(start(a), start(b + timedelta(days=1))) for a, b in exclude]
    return lambda ts: lo <= ts < hi and not any(a <= ts < b for a, b in gaps)


# ---- small helpers -------------------------------------------------------------------------------


def spread(values: Iterable[float], digits: int = 2) -> dict[str, Any]:
    v, places = sorted(values), digits or None
    if not v:
        return {"n": 0, "median": None, "p90": None}
    p90 = v[min(len(v) - 1, int(0.9 * len(v)))]
    return {"n": len(v), "median": round(statistics.median(v), places), "p90": round(p90, places)}


def rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def tally(outcomes: Counter[str]) -> dict[str, Any]:
    judged = sum(n for k, n in outcomes.items() if k not in NOT_COUNTED)
    return {"turns": sum(outcomes.values()), "success_rate": rate(outcomes["ok"], judged), **dict(sorted(outcomes.items()))}


# ---- turns ---------------------------------------------------------------------------------------


def group_turns(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    turns: dict[str, dict[str, Any]] = {}
    for e in events:
        try:
            data = json.loads(e["data"])
        except ValueError:
            data = {}
        turn = turns.setdefault(e["turn_id"], {"id": e["turn_id"], "thread": e["thread_id"], "start": e["ts"], "events": []})
        turn["events"].append((e["ts"], e["type"], data if isinstance(data, dict) else {}))
    return turns


def outcome(turn: dict[str, Any], state: str | None) -> str:
    """``ok``, ``failed``, ``unfinished`` (no result was ever traced), ``interrupted``, ``stopped`` or ``running``.

    ``state`` is the Stream message's own state in newer databases. It settles what the trace cannot tell (stopped by
    Mohit, cut off by a restart) but never turns a failed trace into a success."""
    if state in ("stopped", "interrupted", "failed"):
        return state
    results = [d for _, kind, d in turn["events"] if kind == "result"]
    errors = [d for _, kind, d in turn["events"] if kind == "error"]
    if results and not results[-1].get("is_error"):  # the last one: a failover ends with Codex's result
        return "ok"
    if errors and errors[-1].get("kind") == "cancelled":
        return "stopped"
    if results or errors:
        return "failed"
    return "running" if state in ("running", "queued") else "unfinished"


def approval_wait(turn: dict[str, Any], until: float) -> float:
    """Seconds before ``until`` during which at least one approval was waiting for a click."""
    waiting: set[Any] = set()
    since, total = 0.0, 0.0
    for ts, kind, d in turn["events"]:
        if ts > until:
            break
        if kind == "approval_request":
            since = since if waiting else ts
            waiting.add(d.get("id"))
        elif kind == "approval_resolved" and d.get("id") in waiting:
            waiting.discard(d.get("id"))
            total += 0.0 if waiting else ts - since
    return total + (until - since if waiting else 0.0)


def first(turn: dict[str, Any], kinds: tuple[str, ...]) -> float | None:
    """Seconds from the start of the turn to the main agent's first event of these kinds, approval waits taken out."""
    ts = next((ts for ts, kind, d in turn["events"] if kind in kinds and not d.get("agent")), None)
    return None if ts is None else ts - turn["start"] - approval_wait(turn, ts)


def speed_card(turns: list[dict[str, Any]]) -> dict[str, Any]:
    good = [t for t in turns if t["kind"] == "space" and t["outcome"] == "ok"]
    ends = [(t, t["events"][-1][0]) for t in good]
    return {
        "first_activity_s": spread(x for t in good if (x := first(t, ("text", "tool_use"))) is not None),
        "first_text_s": spread(x for t in good if (x := first(t, ("text",))) is not None),
        "whole_turn_s": spread(end - t["start"] - approval_wait(t, end) for t, end in ends),
        "turns_that_waited_for_approval": sum(any(k == "approval_request" for _, k, _ in t["events"]) for t in good),
    }


# ---- tools ---------------------------------------------------------------------------------------


def tool_failure(result: dict[str, Any] | None) -> str | None:
    """Why a call failed, or None if it worked."""
    if result is None:
        return "no_result"
    preview, ok = str(result.get("preview", "")), result.get("ok", True)
    if ok and not ERROR_TEXT.match(preview):
        return None
    for name, pattern in (("bad_arguments", BAD_ARGS), ("denied", DENIED), ("unknown_tool", UNKNOWN_TOOL)):
        if pattern.search(preview):
            return name
    return "returned_an_error" if ok else "other"


def tool_card(turns: list[dict[str, Any]]) -> dict[str, Any]:
    failures: Counter[str] = Counter()
    per_tool: dict[str, Counter[str]] = defaultdict(Counter)
    called: set[tuple[str, Any, str]] = set()  # (thread, subagent, tool): the first call in a session is the risky one
    firsts = first_bad = 0
    for turn in turns:
        results = {d.get("id"): d for _, kind, d in turn["events"] if kind == "tool_result"}
        for _, kind, d in turn["events"]:
            if kind != "tool_use":
                continue
            name = str(d.get("name", "")).removeprefix("mcp__oni__")
            why = tool_failure(results.get(d.get("id")))
            per_tool[name]["calls"] += 1
            key = (turn["thread"], d.get("agent"), name)
            if key not in called:
                called.add(key)
                firsts += 1
                first_bad += why == "bad_arguments"
            if why:
                failures[why] += 1
                per_tool[name][why] += 1
    calls = sum(c["calls"] for c in per_tool.values())
    failed = sum(failures.values())
    return {
        "calls": calls, "failed": failed, "failure_rate": rate(failed, calls),
        "bad_arguments": failures["bad_arguments"], "bad_arguments_rate": rate(failures["bad_arguments"], calls),
        "failed_for_other_reasons": failed - failures["bad_arguments"],
        "first_calls_in_a_session": firsts, "first_calls_with_bad_arguments": first_bad,
        "failures_by_reason": dict(failures.most_common()),
        "tools_with_failures": {n: dict(c) for n, c in sorted(per_tool.items(), key=lambda kv: -sum(kv[1].values())) if len(c) > 1},
    }


# ---- scheduled tasks -----------------------------------------------------------------------------


def schedule_card(tasks: list[dict[str, Any]], messages: list[dict[str, Any]], turns: dict[str, dict[str, Any]], inside: Window) -> dict[str, Any]:
    """Every run submitted in the window by what really became of its turn, and how often the task list said otherwise."""
    claims = {t["id"]: t.get("last_status") or t["status"] for t in tasks}  # a repeating task's own status is pending again
    runs: Counter[str] = Counter()
    latest: dict[str, str] = {}
    false_done = 0
    for m in messages:
        if m.get("channel") != "scheduled" or m["role"] != "user" or not inside(m["created_at"]):
            continue
        turn, state = turns.get(m.get("turn_id") or ""), m.get("state")
        got = turn["outcome"] if turn else outcome({"events": []}, state)
        got = "completed" if got == "ok" else got
        runs[got] += 1
        if state is None:  # from before messages had a state: every submitted run was recorded as done
            false_done += got not in ("completed", *NOT_COUNTED)
            continue
        prompt = next((str(d.get("text", "")) for _, kind, d in turn["events"] if kind == "prompt"), "") if turn else ""
        if found := TASK_ID.search(prompt):
            latest[found.group(1)] = got
    false_done += sum(claims.get(tid) == "done" and got != "completed" for tid, got in latest.items())
    judged = sum(n for k, n in runs.items() if k not in NOT_COUNTED)
    missed = sum(claims[t["id"]] == "missed" or (t["status"] == "pending" and "min late" in (t.get("note") or ""))
                 for t in tasks if inside(t.get("last_run") or t["created_at"]))
    return {
        "runs_submitted": sum(runs.values()), "runs_by_real_outcome": dict(runs.most_common()),
        "completion_rate": rate(runs["completed"], judged),
        "recorded_done_but_not_completed": false_done, "missed": missed,
        "task_rows_by_status_now": dict(Counter(t["status"] for t in tasks).most_common()),
    }


# ---- cost ----------------------------------------------------------------------------------------


def turn_costs(turns: Iterable[dict[str, Any]]) -> dict[str, float]:
    """What each turn added to its engine session's running total. Needs every turn, not only those in the window."""
    total: dict[str, float] = {}
    costs: dict[str, float] = {}
    for turn in turns:
        for _, kind, d in turn["events"]:
            if kind != "result" or d.get("cost_usd") is None:
                continue
            now, session = float(d["cost_usd"]), d.get("session_id") or turn["id"]
            before = total.get(session, 0.0)
            costs[turn["id"]] = costs.get(turn["id"], 0.0) + (now - before if now >= before else now)
            total[session] = now
    return costs


def cost_card(turns: list[dict[str, Any]], costs: dict[str, float]) -> dict[str, Any]:
    groups: dict[str, list[float]] = defaultdict(list)
    for t in turns:
        if t["id"] in costs and t["outcome"] == "ok":
            groups[f"{t['kind']}/{t['model']}"].append(costs[t["id"]])
    every = [costs[t["id"]] for t in turns if t["id"] in costs]
    return {"total_usd": round(sum(every), 2),
            "by_kind_and_model": {k: {"usd": round(sum(v), 2), "per_turn_usd": spread(v, 4)} for k, v in sorted(groups.items())}}


# ---- the card ------------------------------------------------------------------------------------


def scorecard(data_dir: Path, inside: Window = lambda ts: True) -> dict[str, Any]:
    threads = read(data_dir, "threads.sqlite", "threads")
    messages = read(data_dir, "threads.sqlite", "messages")
    turns = group_turns(read(data_dir, "traces.sqlite", "trace_events"))
    kinds = {t["id"]: t.get("kind") or "chat" for t in threads}
    asked = {m["turn_id"]: m for m in messages if m["role"] == "user" and m.get("turn_id")}
    for t in turns.values():
        m = asked.get(t["id"], {})
        t["kind"] = kinds.get(t["thread"], "deleted")  # the trace outlives its Thread
        t["channel"] = m.get("channel") or "unknown"
        t["model"] = next((d.get("model") or "?" for _, kind, d in reversed(t["events"]) if kind == "turn_started"), "?")
        t["outcome"] = outcome(t, m.get("state"))
    chosen = [t for t in turns.values() if inside(t["start"])]

    by_channel: dict[str, Counter[str]] = defaultdict(Counter)
    by_job: dict[str, Counter[str]] = defaultdict(Counter)
    for t in chosen:
        if t["kind"] in JOB_KINDS:
            by_job[t["kind"]][t["outcome"]] += 1
        else:
            by_channel["deleted thread" if t["kind"] == "deleted" else t["channel"]][t["outcome"]] += 1
    for m in messages:  # a message lost before its turn began has no trace, but Mohit still got no answer
        if m["role"] == "user" and m.get("state") in ("interrupted", "failed") and m.get("turn_id") not in turns and inside(m["created_at"]):
            by_channel[m.get("channel") or "unknown"][m["state"]] += 1

    fresh: dict[str, list[int]] = defaultdict(list)
    for t in threads:
        if t.get("base_tokens") and inside(t["created_at"]):
            fresh[t.get("kind") or "chat"].append(t["base_tokens"])
    return {
        "turns": {"by_channel": {k: tally(v) for k, v in sorted(by_channel.items())},
                  "by_background_job": {k: tally(v) for k, v in sorted(by_job.items())}},
        "tools": tool_card(chosen),
        "space_turn_speed": speed_card(chosen),
        "scheduled_tasks": schedule_card(read(data_dir, "scheduled_tasks.sqlite", "scheduled_tasks"), messages, turns, inside),
        "first_call_tokens": {k: spread(v, 0) for k, v in sorted(fresh.items())},
        "api_equivalent_cost": cost_card(chosen, turn_costs(turns.values())),
        "threads_by_kind": dict(Counter(kinds[t["id"]] for t in threads if inside(t["created_at"])).most_common()),
        "stores_now": {
            "rows": {"threads": len(threads), "messages": len(messages), "trace_events": sum(len(t["events"]) for t in turns.values())},
            "kilobytes": {p.name: round(sum(f.stat().st_size for f in (p, p.with_name(p.name + "-wal")) if f.exists()) / 1024)
                          for p in sorted(data_dir.glob("*.sqlite"))},
        },
    }


def show(value: Any, depth: int = 0) -> None:
    """Nested dicts as an indented outline; a dict of plain values stays on one line."""
    for key, v in value.items():
        if isinstance(v, dict) and any(isinstance(x, dict) for x in v.values()):
            print("  " * depth + key)
            show(v, depth + 1)
        elif isinstance(v, dict):
            print(f"{'  ' * depth}{key}: " + (", ".join(f"{k} {x}" for k, x in v.items()) or "none"))
        else:
            print(f"{'  ' * depth}{key}: {v}")


def day_range(text: str) -> tuple[date, date]:
    first_day, _, last_day = text.partition("..")
    return date.fromisoformat(first_day), date.fromisoformat(last_day or first_day)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Reliability, speed and cost numbers from Oni's own stores (read-only).")
    ap.add_argument("--since", type=date.fromisoformat, help="first day, YYYY-MM-DD (Hong Kong)")
    ap.add_argument("--until", type=date.fromisoformat, help="last day, included")
    ap.add_argument("--exclude", type=day_range, action="append", default=[], metavar="DAY[..DAY]", help="leave days out (repeatable)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--data-dir", type=Path, help="default: ONI_DATA_DIR or ~/.oni")
    a = ap.parse_args(argv)
    data_dir = (a.data_dir or get_settings().data_dir).expanduser()
    if not data_dir.is_dir():
        raise SystemExit(f"no such folder: {data_dir}")
    period = {"since": str(a.since) if a.since else None, "until": str(a.until) if a.until else None,
              "excluded": [f"{x}..{y}" for x, y in a.exclude]}
    card = {"period": period, **scorecard(data_dir, make_window(a.since, a.until, a.exclude))}
    if a.json:
        print(json.dumps(card, indent=2))
    else:
        show(card)


if __name__ == "__main__":
    main()

"""How long someone waits, message by message, through a real backend and a real model.

    python -m evals.agent.speed --repeat 5
    python -m evals.agent.speed --repeat 5 --typed    # as from the dashboard, which tells Oni that someone is writing
    PYTHONPATH=<another checkout>/src python -m evals.agent.speed --repeat 5    # the same questions, another version of Oni

Runs the conversation in :data:`evals.agent.cases.CONVERSATION` in the eval's own temporary world, one run at a time so that
runs do not slow each other down, and prints medians per message, and per step on the way to the first message's first words. Uses the Claude subscription, about $0.15 of API-equivalent
use per run, and stops at the eval's own limit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from functools import partial
from pathlib import Path
from statistics import median
from typing import Any

from evals.agent.cases import CONVERSATION, FIRST, FIRST_TYPED, TYPED
from evals.agent.record import STEPS
from evals.agent.runner import run_all, run_one
from oni.choice import EFFORTS

TIMES = ("first_sign_s", "first_text_s", "total_s")
TOKENS = ("cache_read_input_tokens", "cache_creation_input_tokens", "input_tokens")


def table(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per message of the conversation: the median of every number over the runs that finished."""
    turns = [r["run"]["turns"] for r in results if r.get("run") and r["status"] == "pass"]
    rows = []
    for i in range(len(CONVERSATION.turns)):
        seen = [t[i] for t in turns if len(t) > i]
        row: dict[str, Any] = {"message": i + 1, "n": len(seen)}
        for key in (*TIMES, "steps"):
            values = [t[key] for t in seen if t.get(key) is not None]
            row[key] = round(median(values), 2) if values else None
        for key in TOKENS:
            row[key] = round(median(t["tokens"].get(key, 0) for t in seen)) if seen else None
        rows.append(row)
    return rows


def steps(results: list[dict[str, Any]], message: int = 0) -> list[dict[str, Any]]:
    """The way to one message's first words: when each step began, and how long the step before it took (medians)."""
    seen = [r["run"]["turns"][message].get("marks") or {} for r in results if r.get("run") and r["status"] == "pass"]
    rows = []
    for step, what in STEPS.items():
        if runs := [m for m in seen if step in m]:
            before = list(STEPS)[:list(STEPS).index(step)]
            took = [m[step] - max((m[s] for s in before if s in m), default=0.0) for m in runs]
            rows.append({"at_s": round(median(m[step] for m in runs), 2), "after_s": round(median(took), 2), "n": len(runs), "step": what})
    return rows


def show(rows: list[dict[str, Any]], columns: tuple[str, ...]) -> None:
    print("\n" + "  ".join(columns))
    for row in rows:
        print("  ".join(f"{row[c] if row[c] is not None else '-':>{len(c)}}" for c in columns))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.agent.speed", description="Times a short conversation (uses the subscription).")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=EFFORTS)
    parser.add_argument("--typed", action="store_true", help="say beforehand that someone is writing, as the dashboard does")
    parser.add_argument("--first", action="store_true", help="only the first message of each conversation, for a third of the use")
    parser.add_argument("--json", type=Path, metavar="PATH", help="write the runs here")
    args = parser.parse_args(argv)
    case = (FIRST_TYPED if args.typed else FIRST) if args.first else TYPED if args.typed else CONVERSATION
    results, used = asyncio.run(run_all([case], max(1, args.repeat), args.model, 1, run_one=partial(run_one, effort=args.effort)))
    rows = table(results)
    show(rows, ("message", "n", *TIMES, "steps", *TOKENS))
    show(steps(results), ("at_s", "after_s", "n", "step"))
    if used is not None:
        print(f"5-hour window: {used:.0%} used")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({"rows": rows, "steps": steps(results), "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if all(r["status"] == "pass" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""How long someone waits, message by message, through a real backend and a real model.

    python -m evals.agent.speed --repeat 5
    PYTHONPATH=<another checkout>/src python -m evals.agent.speed --repeat 5    # the same questions, another version of Oni

Runs the conversation in :data:`evals.agent.cases.CONVERSATION` in the eval's own temporary world, one run at a time so that
runs do not slow each other down, and prints medians per message. Uses the Claude subscription, about $0.15 of API-equivalent
use per run, and stops at the eval's own limit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from statistics import median
from typing import Any

from evals.agent.cases import CONVERSATION
from evals.agent.runner import run_all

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.agent.speed", description="Times a short conversation (uses the subscription).")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--model")
    parser.add_argument("--json", type=Path, metavar="PATH", help="write the runs here")
    args = parser.parse_args(argv)
    results, used = asyncio.run(run_all([CONVERSATION], max(1, args.repeat), args.model, 1))
    rows = table(results)
    columns = ("message", "n", *TIMES, "steps", *TOKENS)
    print("\n" + "  ".join(columns))
    for row in rows:
        print("  ".join(f"{row[c] if row[c] is not None else '-':>{len(c)}}" for c in columns))
    if used is not None:
        print(f"5-hour window: {used:.0%} used")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({"rows": rows, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if all(r["status"] == "pass" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

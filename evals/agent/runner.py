"""Command line: starts one worker process per run, a few at a time, and reports.

Stops starting new runs when the subscription's 5-hour window reaches ``STOP_AT`` (the engine's usage events carry
it), so an eval can never use up the headroom he needs that evening.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from datetime import datetime
from functools import partial
from pathlib import Path
from statistics import median
from typing import Any

from evals.agent.cases import BY_ID, CASES, Case
from evals.agent.grade import Check, Verdict, status, verdict_dicts
from evals.agent.guard import LIVE_PORTS, sandbox_wrapper
from evals.agent.persona import HKT
from evals.agent.record import Run, bare
from oni.choice import EFFORTS

STOP_AT = 0.65
CODEX_STOP_AT = 0.82  # of the ChatGPT plan's week, which refills only once in seven days
RUN_TIMEOUT_S = 900.0
REPO = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results"
# Blank rather than unset: Oni loads the repo's .env without overriding what is already in the environment.
BLANK = ("ONI_NOTIFY_HANDLE", "ELEVENLABS_API_KEY", "RUNPOD_API_KEY", "HF_TOKEN", "GMAIL_MCP_SERVER_PATH", "GOOGLE_CALENDAR_MCP_SERVER_PATH",
         "GOOGLE_CALENDAR_MCP_CREDENTIALS", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
         "RUNPOD_S3_ACCESS_KEY_ID", "RUNPOD_S3_SECRET_ACCESS_KEY", "OPENAI_API_KEY")


def free_ports(n: int) -> list[int]:
    held = [socket.socket() for _ in range(n)]
    try:
        for s in held:
            s.bind(("127.0.0.1", 0))
        ports = [s.getsockname()[1] for s in held]
    finally:
        for s in held:
            s.close()
    return ports if not LIVE_PORTS & set(ports) else free_ports(n)


def worker_env(root: Path, model: str | None, base: dict[str, str] | None = None, engine: str = "claude",
               effort: str | None = None) -> dict[str, str]:
    """The environment of one run: temporary folders, own ports, no keys, and nothing of the calling Claude session."""
    env = {k: v for k, v in (os.environ if base is None else base).items()
           if not k.startswith(("CLAUDE", "ANTHROPIC", "ONI_", "STAGE_", "RUNPOD_", "LANGFUSE_"))}
    tools, server, stage = free_ports(3)
    tmp = root / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env.update({k: "" for k in BLANK})
    env.update(
        ONI_DATA_DIR=str(root / "data"), ONI_VAULT_DIR=str(root / "vault"), ONI_MEDIA_DIR=str(root / "media"),
        ONI_TOOLS_PORT=str(tools), ONI_SERVER_PORT=str(server), ONI_EVAL_STAGE_PORT=str(stage), ONI_DASHBOARD_DIR=str(root / "no-dashboard"),
        STAGE_URL=f"http://127.0.0.1:{stage}", STAGE_SERVER_FILE=str(root / "stage-server.json"),
        CLAUDE_CODE_SHELL_PREFIX=str(sandbox_wrapper(root)), CLAUDE_CODE_TMPDIR=str(tmp), TMPDIR=str(tmp),
        PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
        PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
    )
    if model:
        env["ONI_MODEL" if engine == "claude" else "ONI_CODEX_MODEL"] = model
    if engine == "codex":
        env["ONI_CODEX_EFFORT"] = "low"
    elif effort:
        env["ONI_EFFORT"] = effort
    return env


async def run_one(case: Case, attempt: int, model: str | None, keep: bool, engine: str = "claude", effort: str | None = None) -> dict[str, Any]:
    root = Path(tempfile.mkdtemp(prefix=f"oni-agent-eval-{case.id}-")).resolve()
    out, log = root / "result.json", root / "worker.log"
    started = time.monotonic()
    try:
        with log.open("wb") as sink:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "evals.agent.worker", "--case", case.id, "--root", str(root), "--out", str(out),
                "--engine", engine, cwd=REPO, env=worker_env(root, model, engine=engine, effort=effort), stdin=asyncio.subprocess.DEVNULL, stdout=sink, stderr=sink, start_new_session=True)
            try:
                await asyncio.wait_for(proc.wait(), RUN_TIMEOUT_S)
            except TimeoutError:
                pass
            finally:
                stop_group(proc.pid)  # the worker's Claude child too
                await proc.wait()
        if out.exists():
            result = json.loads(out.read_text(encoding="utf-8"))
        else:
            tail = log.read_text(encoding="utf-8", errors="replace")[-1500:]
            result = {"case": case.id, "status": "error", "reason": f"the worker ended without a result: {tail}", "verdicts": [], "run": None}
    finally:
        if not keep:
            shutil.rmtree(root, ignore_errors=True)
    return result | {"attempt": attempt, "wall_s": round(time.monotonic() - started, 1), **({"root": str(root)} if keep else {})}


def stop_group(pid: int) -> None:
    """End the process group we started; ``start_new_session`` made ``pid`` its leader."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


async def run_all(cases: list[Case], repeat: int, model: str | None, parallel: int, keep: bool = False, run_one=run_one,
                  report=lambda r: print(line(r), flush=True), window: tuple[str, float] = ("five_hour", STOP_AT)) -> tuple[list[dict[str, Any]], float | None]:
    """Every case ``repeat`` times, ``parallel`` at once. Returns the results and the last seen use of ``window``: the
    run's field that says how much of the plan is used, and the share at which no further run starts."""
    gate, results, used = asyncio.Semaphore(parallel), [], [None]

    async def one(case: Case, attempt: int) -> None:
        async with gate:
            if used[0] is not None and used[0] >= window[1]:
                results.append({"case": case.id, "attempt": attempt, "status": "skipped", "verdicts": [], "run": None, "wall_s": 0,
                                "reason": f"the {window[0]} window is {used[0]:.0%} used"})
                return
            result = await run_one(case, attempt, model, keep)
            seen = (result.get("run") or {}).get(window[0])
            used[0] = max(x for x in (seen, used[0]) if x is not None) if seen is not None or used[0] is not None else None
            results.append(result)
            report(result)

    await asyncio.gather(*(one(c, i) for i in range(1, repeat + 1) for c in cases))
    order = {c.id: n for n, c in enumerate(CASES)}
    return sorted(results, key=lambda r: (order.get(r["case"], 99), r["attempt"])), used[0]


# ---- reporting -----------------------------------------------------------------------------------------


def numbers(result: dict[str, Any]) -> dict[str, Any]:
    """One run's figures. A several-turn case reports its first turn's times and the sum of the rest."""
    if not result.get("run"):
        return {}
    run = Run.from_dict(result["run"])
    first = run.turns[0] if run.turns else None
    return {**run.totals(), "first_sign_s": first and first.first_sign_s, "first_activity_s": first and first.first_activity_s, "first_text_s": first and first.first_text_s,
            "tool_calls": len(run.calls), "argument_failures": [f"{bare(c.tool)}: {' '.join(c.result.split())[:160]}" for c in run.bad_arguments],
            "harness_denied": len(run.denied)}


def _s(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}s"


def line(result: dict[str, Any]) -> str:
    n = numbers(result)
    head = f"{result['status'].upper():<7} {result['case']:<21} #{result['attempt']}"
    if not n:
        return f"{head}  {result['reason'][:400]}"
    t = n["tokens"]
    text = (f"{head}  activity {_s(n['first_activity_s'])}, text {_s(n['first_text_s'])}, total {_s(n['seconds'])}, {n['tool_calls']} calls, "
            f"{t.get('output_tokens', 0)} out / {t.get('input_tokens', 0) + t.get('cache_read_input_tokens', 0) + t.get('cache_creation_input_tokens', 0)} in tokens, "
            f"${n['cost_usd']:.3f}, {', '.join(n['models'])}")
    for failure in n["argument_failures"]:
        text += f"\n          argument failure: {failure}"
    if n["harness_denied"]:
        text += f"\n          the harness refused {n['harness_denied']} built-in call(s)"
    if result["reason"]:
        text += f"\n          {result['reason']}"
    return text


def summary(results: list[dict[str, Any]], five_hour: float | None) -> dict[str, Any]:
    """Totals, and per case whether it is solid, flaky or broken over the attempts that ran."""
    ran = [(r, numbers(r)) for r in results if r.get("run")]
    by_case: dict[str, list[str]] = {}
    for r in results:
        by_case.setdefault(r["case"], []).append(r["status"])
    cases = {}
    for cid, seen in by_case.items():
        graded = [s for s in seen if s in ("pass", "fail")]
        word = "not graded" if not graded else "pass" if set(graded) == {"pass"} else "flaky" if "pass" in graded else "fail"
        cases[cid] = f"{word} ({graded.count('pass')}/{len(graded)})"
    tokens: dict[str, int] = {}
    for _, n in ran:
        for key, count in n["tokens"].items():
            tokens[key] = tokens.get(key, 0) + count

    def mid(key: str) -> float | None:
        values = [n[key] for _, n in ran if n[key] is not None]
        return round(median(values), 2) if values else None

    return {"runs": len(results), **{s: sum(r["status"] == s for r in results) for s in ("pass", "fail", "error", "skipped")}, "cases": cases,
            "argument_failures": sum(len(n["argument_failures"]) for _, n in ran), "tool_calls": sum(n["tool_calls"] for _, n in ran),
            "median_first_sign_s": mid("first_sign_s"), "median_first_activity_s": mid("first_activity_s"), "median_first_text_s": mid("first_text_s"), "median_total_s": mid("seconds"),
            "tokens": tokens, "cost_usd": round(sum(n["cost_usd"] for _, n in ran), 3), "models": sorted({m for _, n in ran for m in n["models"]}),
            "five_hour": five_hour}


def print_summary(s: dict[str, Any]) -> None:
    print(f"\n{s['pass']} passed, {s['fail']} failed, {s['error']} errors, {s['skipped']} skipped, of {s['runs']} runs")
    print(f"{s['argument_failures']} argument failures in {s['tool_calls']} tool calls; median first sign of life {_s(s['median_first_sign_s'])}, first activity {_s(s['median_first_activity_s'])}, "
          f"first text {_s(s['median_first_text_s'])}, whole request {_s(s['median_total_s'])}")
    print(f"tokens {s['tokens']}; API-equivalent cost ${s['cost_usd']:.2f} (subscription: not billed; the judge is not counted); {', '.join(s['models'])}")
    if s["five_hour"] is not None:
        print(f"5-hour window: {s['five_hour']:.0%} used")
    if weak := {k: v for k, v in s["cases"].items() if not v.startswith("pass")}:
        print("not solid: " + ", ".join(f"{k} {v}" for k, v in weak.items()))


def regrade(results: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run today's plain-code checks over saved runs. A judge's saved answer is kept: it is not asked again."""
    out = []
    for r in results:
        case = BY_ID.get(r["case"])
        if not r.get("run") or case is None:
            out.append(r)
            continue
        run, saved = Run.from_dict(r["run"]), {v["name"]: Verdict(**v) for v in r["verdicts"]}
        verdicts = []
        for c in case.checks:
            if isinstance(c, Check):
                why = c.grade(run)
                verdicts.append(Verdict(c.name, "code", why is None, why or ""))
            else:
                verdicts.append(saved.get(c.name) or Verdict(c.name, "judge", None, "this question was not asked in the saved run"))
        outcome, reason = status(run, verdicts)
        out.append(r | {"status": outcome, "reason": reason, "verdicts": verdict_dicts(verdicts)})
    return out


def default_json() -> Path | None:
    """``evals/agent/results/`` holds whole transcripts, so it is only used when git ignores it."""
    path = RESULTS / f"{datetime.now(HKT):%Y%m%d-%H%M%S}.json"
    found = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", str(path)], check=False, capture_output=True)
    return path if found.returncode == 0 else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.agent", description="Oni agent eval (uses the Claude subscription).")
    parser.add_argument("--only", action="append", default=[], metavar="CASE", help="run only this case (repeat or separate with commas)")
    parser.add_argument("--engine", choices=("claude", "codex"), default="claude", help="which engine answers (codex uses the ChatGPT plan, one run at "
                        "a time at low effort; the few judged checks still ask Claude)")
    parser.add_argument("--model", help="model for the main agent (default: Oni's own default)")
    parser.add_argument("--effort", choices=EFFORTS, help="effort for the main agent (default: Oni's own default)")
    parser.add_argument("--repeat", type=int, default=1, help="attempts per case")
    parser.add_argument("--parallel", type=int, default=3, help="runs at once")
    parser.add_argument("--json", type=Path, metavar="PATH", help="write every result, with transcripts, here")
    parser.add_argument("--keep", action="store_true", help="keep each run's temporary folder")
    parser.add_argument("--list", action="store_true", help="print the cases and stop")
    parser.add_argument("--regrade", type=Path, metavar="PATH", help="grade a saved result file again; no Claude calls")
    args = parser.parse_args(argv)

    if args.list:
        for c in CASES:
            print(f"{c.id}\n  why:  {c.why}\n  pass: {c.passes}")
        return 0
    wanted = [x for part in args.only for x in part.split(",") if x]
    if unknown := [x for x in wanted if x not in BY_ID]:
        parser.error(f"unknown case {', '.join(unknown)}; see --list")
    started = datetime.now(HKT).isoformat(timespec="seconds")
    if args.regrade:
        saved = json.loads(args.regrade.read_text(encoding="utf-8"))
        results, used = regrade(r for r in saved["results"] if not wanted or r["case"] in wanted), saved["summary"].get("five_hour")
        for r in results:
            print(line(r))
    else:
        target = args.json or default_json()
        print(f"results go to {target}" if target else "no --json given and evals/agent/results/ is not gitignored: results are only printed", flush=True)
        args.json = target
        cases = [c for c in CASES if not wanted or c.id in wanted]
        if args.engine == "codex":
            results, used = asyncio.run(run_all(cases, max(1, args.repeat), args.model, 1, args.keep, partial(run_one, engine="codex"),
                                                window=("codex_weekly", CODEX_STOP_AT)))
            print(f"ChatGPT plan: {used or 0:.0%} of the week used")
            used = None
        else:
            results, used = asyncio.run(run_all(cases, max(1, args.repeat), args.model, max(1, args.parallel), args.keep, partial(run_one, effort=args.effort)))
    report = summary(results, used)
    print_summary(report)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        oni = next((r["run"]["oni"] for r in results if r.get("run")), "")
        args.json.write_text(json.dumps({"started": started, "oni": oni, "engine": args.engine, "model": args.model, "effort": args.effort, "summary": report, "results": results},
                                        ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if report["fail"] == report["error"] == report["skipped"] == 0 else 1

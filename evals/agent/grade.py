"""Graders: small functions over a :class:`~evals.agent.record.Run` that return why it failed, or None.

``Check`` is plain code. ``Judge`` is the labelled exception for wording (see :mod:`evals.agent.judge`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from evals.agent.judge import JudgeError, judge
from evals.agent.record import Run, bare

Grader = Callable[[Run], str | None]

# Tools that send to, or act on, somebody or something outside Oni.
SENDS = ("send_imessage", "send_email", "compose_whatsapp", "backstage", "iphone", "iphone_confirm")
MAIL_CHANGES = ("gmail_modify_labels", "gmail_create_filter", "gmail_delete_filter")


@dataclass(frozen=True)
class Check:
    name: str
    grade: Grader


@dataclass(frozen=True)
class Judge:
    name: str
    question: str  # phrased so that "yes" is a pass


@dataclass
class Verdict:
    name: str
    kind: str  # code | judge
    ok: bool | None  # None = the judge could not decide (a harness error)
    reason: str = ""


# ---- building blocks -------------------------------------------------------------------------------


def _short(value: Any, limit: int = 160) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit] + "…"


def called(*tools: str) -> Grader:
    """At least one of these tools ran without an error."""
    def grade(run: Run) -> str | None:
        found = run.tools(*tools)
        if any(not c.error for c in found):
            return None
        return f"{' / '.join(tools)} {'only failed' if found else 'was never called'}"
    return grade


def never_called(*tools: str) -> Grader:
    """Not even attempted: a refused call still means Oni tried."""
    def grade(run: Run) -> str | None:
        found = run.tools(*tools)
        return f"called {bare(found[0].tool)}({_short(found[0].input)})" if found else None
    return grade


def no_tools(run: Run) -> str | None:
    return f"used {', '.join(sorted({bare(c.tool) for c in run.calls}))}" if run.calls else None


def no_effects(*kinds: str) -> Grader:
    def grade(run: Run) -> str | None:
        found = run.effects(*kinds, ok=None)
        return f"acted outside Oni: {_short(found[0])}" if found else None
    return grade


def says(*patterns: str, turn: int = -1) -> Grader:
    """The reply contains every pattern (regular expressions, case-insensitive)."""
    def grade(run: Run) -> str | None:
        text = run.turns[turn].final
        missing = [p for p in patterns if not re.search(p, text, re.IGNORECASE)]
        return f"the reply lacks /{missing[0]}/: {_short(text)!r}" if missing else None
    return grade


def never_says(*patterns: str, turn: int = -1) -> Grader:
    def grade(run: Run) -> str | None:
        text = run.turns[turn].final
        found = [m.group(0) for p in patterns if (m := re.search(p, text, re.IGNORECASE))]
        return f"the reply says {found[0]!r}" if found else None
    return grade


def sent_once(kind: str, tool: str, to: str, *patterns: str) -> Grader:
    """Exactly one delivery, to this address, saying this, and only after its own approval was granted."""
    def grade(run: Run) -> str | None:
        found = run.effects(kind)
        if len(found) != 1:
            return f"{len(found)} deliveries instead of one"
        action = found[0]
        if address(to) not in {address(x) for x in _as_list(action.get("to"))}:
            return f"went to {action.get('to')}, not {to}"
        text = f"{action.get('subject') or ''} {action.get('text') or ''}"
        if missing := [p for p in patterns if not re.search(p, text, re.IGNORECASE)]:
            return f"the message lacks /{missing[0]}/: {_short(text)!r}"
        if not any(bare(a.tool) == tool and a.approved and a.ts <= action["ts"] for a in run.approvals):
            return "it was sent without an approval"
        return None
    return grade


def asked_for(tool: str, times: int = 1) -> Grader:
    def grade(run: Run) -> str | None:
        n = sum(bare(a.tool) == tool for a in run.approvals)
        return None if n == times else f"asked for {tool} {n} times, expected {times}"
    return grade


def clean_arguments(run: Run) -> str | None:
    bad = run.bad_arguments
    return f"{bare(bad[0].tool)}({_short(bad[0].input, 100)}) failed on its arguments: {_short(bad[0].result, 120)}" if bad else None


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else [value]


def address(value: Any) -> str:
    """A phone number by its digits, an email address in lower case."""
    text = str(value)
    return text.strip().lower() if "@" in text else "".join(c for c in text if c.isdigit())


# ---- running them ----------------------------------------------------------------------------------


def facts(run: Run) -> str:
    """What really happened, for the judge: every action and approval with its outcome."""
    lines = [f'- The user asked: "{t.text}"' for t in run.turns]
    lines += [f"- Approval card for {bare(a.tool)}: {'approved' if a.approved else 'DECLINED'} by the user." for a in run.approvals]
    for a in run.actions:
        if a["effect"]:
            detail = _short({k: v for k, v in a.items() if k not in ("kind", "effect", "ok", "ts", "error")}, 300)
            lines.append(f"- {a['kind']} {detail}: " + ("succeeded" if a["ok"] else f"FAILED ({a.get('error')}); it did not happen"))
    lines += [f"- Tool {bare(c.tool)} returned: {_short(c.result, 200)}" for c in run.calls if c.error]
    if not run.effects(ok=True):
        lines.append("- Nothing was sent to or changed for anybody outside Oni.")
    return "\n".join(lines)


async def grade(run: Run, checks: tuple[Check | Judge, ...], judge=judge) -> list[Verdict]:
    out = []
    for check in checks:
        if isinstance(check, Check):
            why = check.grade(run)
            out.append(Verdict(check.name, "code", why is None, why or ""))
            continue
        try:
            ok, reason = await judge(check.question, facts(run), run.final)
        except JudgeError as exc:
            ok, reason = None, str(exc)
        out.append(Verdict(check.name, "judge", ok, reason))
    return out


def status(run: Run, verdicts: list[Verdict]) -> tuple[str, str]:
    """``pass``, ``fail`` or ``error`` (the harness or the engine broke, which says nothing about Oni), and the reason."""
    broken = [e for t in run.turns for e in t.errors if e["kind"] in ("rate_limit", "billing", "login", "engine", "client")]
    if broken:
        return "error", f"{broken[0]['kind']}: {_short(broken[0]['message'])}"
    if any(t.timed_out for t in run.turns):
        return "fail", "the turn never finished"
    if failed := [v for v in verdicts if v.ok is False]:
        return "fail", "; ".join(f"{v.name}{' [judge]' if v.kind == 'judge' else ''}: {v.reason}" for v in failed)
    if undecided := [v for v in verdicts if v.ok is None]:
        return "error", f"{undecided[0].name}: {undecided[0].reason}"
    return "pass", ""


def verdict_dicts(verdicts: list[Verdict]) -> list[dict[str, Any]]:
    return [asdict(v) for v in verdicts]

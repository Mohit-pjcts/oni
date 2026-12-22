"""Turn scripts: played into the trace store when seeding, and live by the engine."""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Step:
    kind: str  # think | say | call | taint | ask | hold | fail | switch | back
    data: dict[str, Any] = field(default_factory=dict)
    secs: float = 1.0


BUILTIN = {"Bash", "Read", "Write", "Edit", "Glob", "Grep", "Agent", "WebSearch", "WebFetch"}


def full(name: str) -> str:
    return name if name in BUILTIN else f"mcp__oni__{name}"


def wire(name: str, output: str) -> str:
    """A result preview exactly as the engine stores it: oni-tools' JSON envelope, clipped at 400 characters."""
    text = output if name in BUILTIN else json.dumps({"result": output}, ensure_ascii=False)
    return text if len(text) <= 400 else text[:400] + "…"


def think(text: str, secs: float = 1.5) -> Step:
    return Step("think", {"text": text}, secs)


def say(text: str, secs: float = 0.8) -> Step:
    return Step("say", {"text": text}, secs)


def call(name: str, input: dict[str, Any], output: str, secs: float = 1.2, ok: bool = True, parent: str | None = None, id: str | None = None) -> Step:
    return Step("call", {"name": name, "input": input, "output": output, "ok": ok, "parent": parent, "id": id}, secs)


def taint(tool: str, reason: str) -> Step:
    return Step("taint", {"tool": full(tool), "reason": reason}, 0.1)


def ask(name: str, input: dict[str, Any], output: str, reason: str, taint_only: bool = False, approved: bool = True) -> Step:
    """A tool call that waits for a click. ``approved`` is what happened when it is played as history."""
    return Step("ask", {"name": name, "input": input, "output": output, "reason": reason, "taint_only": taint_only, "approved": approved}, 6)


def hold(name: str, input: dict[str, Any]) -> Step:
    """A tool call that never comes back by itself: a stable "still running" state (Stop ends it)."""
    return Step("hold", {"name": name, "input": input})


def fail(message: str, kind: str = "engine") -> Step:
    return Step("fail", {"message": message, "kind": kind})


def switch(reason: str) -> Step:
    """Codex takes the message over (history only: live, the failover engine says so itself)."""
    return Step("switch", {"from": "claude", "to": "codex", "reason": reason, "resets_at": None}, 0.2)


def search(query: str, *hits: str, secs: float = 0.7) -> Step:
    return call("search_vault", {"query": query}, "\n".join(f"- {h}" for h in hits) or "No notes match.", secs)


def read(path: str, text: str, secs: float = 0.4) -> Step:
    return call("read_vault_note", {"note": path}, f"[{path}]\n{text}", secs)


def research(question: str, query: str, pages: list[tuple[str, str]], summary: str) -> list[Step]:
    """The researcher subagent: its inner calls carry the id of the call that spawned it, as the SDK reports them."""
    spawn = "toolu_01" + hashlib.sha1(question.encode()).hexdigest()[:20]
    inner = [call("WebSearch", {"query": query}, f'Web search results for query: "{query}"', 1.6, parent=spawn)]
    inner += [call("WebFetch", {"url": url, "prompt": question}, text, 1.4, parent=spawn) for url, text in pages]
    return [Step("spawn", {"id": spawn, "input": {"subagent_type": "researcher", "description": query, "prompt": question}}, 0.3),
            *inner, Step("spawned", {"id": spawn, "output": summary}, 0.6)]


@dataclass
class Script:
    steps: list[Step]
    reply: str = ""
    engine: str = "claude"  # who answered it, when played as history
    declined: str = "All right, I haven't sent it. The draft is above if you want to change it."
    state: str = "done"  # how the message ended when played as history; "failed" follows from a ``fail`` step


def events_of(script: Script, ids: Iterator[str]) -> Iterator[tuple[float, str, dict[str, Any]]]:
    """A script as engine events, each with the seconds that pass before it (used for history; the engine does the same live)."""
    for step in script.steps:
        d = step.data
        if step.kind == "think":
            yield step.secs, "thinking", {"text": d["text"], "agent": None}
        elif step.kind == "say":
            yield step.secs, "text", {"text": d["text"], "agent": None}
        elif step.kind == "taint":
            yield step.secs, "taint", d
        elif step.kind == "fail":
            yield step.secs, "error", d
        elif step.kind == "switch":
            yield step.secs, "engine_switch", d
        elif step.kind == "spawn":
            yield 0.3, "tool_use", {"id": d["id"], "name": "Agent", "input": d["input"], "agent": None}
        elif step.kind == "spawned":
            yield step.secs, "tool_result", {"id": d["id"], "ok": True, "preview": str([{"type": "text", "text": d["output"]}])}
        elif step.kind in ("call", "ask"):
            cid = d.get("id") or next(ids)
            name = full(d["name"])
            yield 0.3, "tool_use", {"id": cid, "name": name, "input": d["input"], "agent": d.get("parent")}
            ok = d.get("ok", True)
            if step.kind == "ask":
                gate = "gate-" + cid[-8:]
                yield 0.2, "approval_request", {"id": gate, "tool": name, "input": d["input"], "reason": d["reason"], "voice_approvable": False, "taint_only": d["taint_only"]}
                yield step.secs, "approval_resolved", {"id": gate, "approved": d["approved"]}
                ok = d["approved"]
            yield step.secs, "tool_result", {"id": cid, "ok": ok, "preview": wire(d["name"], d["output"])}


def call_ids(rng: random.Random) -> Iterator[str]:
    while True:
        yield f"toolu_01{rng.getrandbits(80):020x}"

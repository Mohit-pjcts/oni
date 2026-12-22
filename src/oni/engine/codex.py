"""Codex engine (PLAN Phase B): the failover brain, run via the installed `codex` CLI on the ChatGPT login.

Used when the Claude engine hits its usage limit (see :class:`FailoverEngine`). Deliberately a
*degraded, read-mostly* mode:

* It mounts oni-tools with an explicit ``enabled_tools`` allowlist (:data:`SAFE_TOOLS`). No tool that
  sends, spends, deletes, runs shortcuts or drives the Mac is on it, and Codex's own shell runs in the
  ``workspace-write`` sandbox (no network) in Oni's scratch dir. So the taint gate has nothing left to
  gate: the dangerous edges are simply absent. (Claude's approval cards cannot be rendered by
  ``codex exec``, which cannot pause for a click, so this is the honest design rather than a fake gate.)
* ``--ignore-user-config`` keeps Mohit's other Codex MCP servers out; auth still comes from CODEX_HOME.
* ``OPENAI_API_KEY`` is stripped so Codex can only use the ChatGPT login (a plan, not per-token billing).
* Context carries over by replaying Oni's own transcript into the prompt each turn (no native session).

Event shapes verified live (STEPS §12): ``thread.started``, ``item.started|completed`` of type
``agent_message`` / ``mcp_tool_call{server,tool,arguments,result,error,status}`` / ``command_execution``,
``turn.completed``. A server needs ``default_tools_approval_mode="approve"`` or exec refuses every
MCP call ("requires approval, but approval policy is never").
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from oni.activity import result_text, vault_touch
from oni.approvals import ApprovalBroker
from oni.config import Settings, get_settings
from oni.engine.base import TurnRequest, record_user, take_carryover
from oni.events import Event
from oni.threads import ThreadStore
from oni.tools.codex_tools import parse_jsonl

log = logging.getLogger(__name__)

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "codex.md"
TURN_TIMEOUT_S = 900

# Everything Codex may call. Read-only or local-and-reversible, no outbound or spending tool. Guarded by
# tests: none may match policy.ALWAYS_ASK_ONI / TAINTED_ASK_ONI, and each must exist in the tool server.
SAFE_TOOLS = (
    "search_vault", "read_vault_note", "vault_writeback", "write_vault_note", "update_vault_note",
    "list_board_tasks", "add_board_task", "update_board_task", "move_board_task", "delete_board_task",
    "schedule_list", "schedule_add", "schedule_update", "schedule_delete",
    "list_media", "notify_me",
    "search_emails", "read_email", "get_thread", "list_inbox_threads", "list_email_labels", "list_email_filters",
    "google_calendar_now", "google_calendar_list", "google_calendar_events", "google_calendar_search",
    "google_calendar_get_event", "google_calendar_freebusy",
    "calendar_list_events", "reminders_list", "notes_list", "contacts_search",
)


def _preview(result: Any) -> str:
    if isinstance(result, dict):
        parts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict)]
        return "\n".join(p for p in parts if p)[:400]
    return str(result or "")[:400]


class CodexEngine:
    name = "codex"

    def __init__(self, threads: ThreadStore, approvals: ApprovalBroker | None = None, settings: Settings | None = None,
                 runner=None) -> None:
        self.threads = threads
        self.approvals = approvals
        self.settings = settings or get_settings()
        self._runner = runner or self._spawn
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._stopping: set[str] = set()  # threads whose running turn Mohit stopped

    @staticmethod
    def available() -> bool:
        return shutil.which("codex") is not None

    def build_args(self, prompt: str, scratch: Path, model: str | None) -> list[str]:
        tools = json.dumps(list(SAFE_TOOLS))
        args = [
            "exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "--ephemeral",
            "-s", "workspace-write", "-C", str(scratch),
            "-c", f'mcp_servers.oni.url="{self.settings.tools_url}"',
            "-c", f"mcp_servers.oni.enabled_tools={tools}",
            "-c", 'mcp_servers.oni.default_tools_approval_mode="approve"',
        ]
        if model:
            args += ["-m", model]
        return [*args, prompt]

    async def _spawn(self, args: list[str], cwd: Path, thread_id: str) -> AsyncIterator[dict]:
        exe = shutil.which("codex")
        if not exe:
            yield {"type": "error", "message": "the `codex` CLI is not installed"}
            return
        env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "CODEX_API_KEY")}
        proc = await asyncio.create_subprocess_exec(
            exe, *args, cwd=str(cwd), env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        self._procs[thread_id] = proc
        try:
            assert proc.stdout is not None
            async with asyncio.timeout(TURN_TIMEOUT_S):
                async for raw in proc.stdout:
                    for event in parse_jsonl(raw.decode("utf-8", "replace")):
                        yield event
                await proc.wait()
            if proc.returncode:
                yield {"type": "error", "message": f"codex stopped with exit code {proc.returncode}"}
        except TimeoutError:
            proc.kill()
            yield {"type": "error", "message": f"codex timed out after {TURN_TIMEOUT_S}s"}
        finally:
            if proc.returncode is None:
                proc.kill()
            self._procs.pop(thread_id, None)

    async def run_turn(self, request: TurnRequest) -> AsyncIterator[Event]:
        thread = self.threads.get(request.thread_id)
        if thread is None:
            yield Event("error", {"message": f"unknown thread {request.thread_id}", "kind": "client"})
            return
        carry = take_carryover(self.threads, thread)
        record_user(self.threads, thread.id, request)
        prompt = (
            PROMPT.read_text(encoding="utf-8")
            + (f"\n\n## Context for this Space\n\n{request.preamble}" if request.preamble else "")
            + (f"\n\n{carry}" if carry else "")
            + "\n\n## Conversation so far (the last USER message is the one to answer now)\n\n"
            + self.threads.replay_prompt(thread.id, upto=request.user_message_id)
        )
        scratch = Path(request.cwd) if request.cwd else self.settings.data_dir / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        yield Event("turn_started", {"thread_id": thread.id, "engine": self.name, "model": request.model or "default"})

        texts: list[str] = []
        calls: dict[str, tuple[str, Any]] = {}  # tool_use id -> (name, input), until its result arrives
        codex_thread: str | None = None
        failed: str | None = None
        completed = False
        self._stopping.discard(thread.id)
        async for ev in self._runner(self.build_args(prompt, scratch, request.model), scratch, thread.id):
            kind, item = ev.get("type"), ev.get("item") or {}
            if kind == "thread.started":
                codex_thread = ev.get("thread_id")
            elif kind == "item.completed" and item.get("type") == "agent_message":
                texts.append(item.get("text", ""))
                yield Event("text", {"text": item.get("text", ""), "agent": None})
            elif kind == "item.started" and item.get("type") == "mcp_tool_call":
                calls[item["id"]] = (f"mcp__{item['server']}__{item['tool']}", item.get("arguments"))
                yield Event("tool_use", {"id": item["id"], "name": f"mcp__{item['server']}__{item['tool']}",
                                         "input": item.get("arguments"), "agent": None})
            elif kind == "item.completed" and item.get("type") == "mcp_tool_call":
                err = item.get("error")
                yield Event("tool_result", {"id": item["id"], "ok": not err and item.get("status") == "completed",
                                            "preview": (err or {}).get("message", "") if err else _preview(item.get("result"))})
                name, tool_input = calls.pop(item["id"], ("", None))
                if name and not err and (touch := vault_touch(name, tool_input, result_text(item.get("result")), self.settings.vault_dir)):
                    yield Event("vault_touch", {**touch, "agent": None})
            elif kind == "item.started" and item.get("type") == "command_execution":
                yield Event("tool_use", {"id": item["id"], "name": "Bash", "input": {"command": item.get("command")}, "agent": None})
            elif kind == "item.completed" and item.get("type") == "command_execution":
                yield Event("tool_result", {"id": item["id"], "ok": item.get("exit_code") == 0,
                                            "preview": str(item.get("aggregated_output", ""))[:400]})
            elif kind == "turn.completed":  # errors before it were ones codex recovered from (a dropped connection)
                completed, failed = True, None
            elif kind in ("error", "turn.failed") and not completed:
                failed = failed or ev.get("message") or (ev.get("error") or {}).get("message") or "codex failed"

        if thread.id in self._stopping:
            self._stopping.discard(thread.id)
            yield Event("error", {"message": "stopped", "kind": "cancelled"})
            return
        final = texts[-1] if texts else ""
        if failed or not final:  # half an answer is no answer: it stays visible as text events, but is not a reply
            yield Event("error", {"message": failed or "codex stopped without an answer", "kind": "engine"})
            return
        self.threads.append(thread.id, "assistant", final, engine=self.name, channel=request.channel,
                            turn_id=request.turn_id, reply_to=request.user_message_id)
        self.threads.set_session(thread.id, self.name, codex_thread)
        yield Event("result", {"text": final, "session_id": codex_thread, "is_error": False, "cost_usd": None, "turns": len(texts)})

    async def stop(self, thread_id: str) -> bool:
        proc = self._procs.get(thread_id)
        if self.approvals:
            self.approvals.deny_all(thread_id)
        if proc is None or proc.returncode is not None:
            return False
        self._stopping.add(thread_id)
        proc.kill()
        return True

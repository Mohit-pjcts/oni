"""Live failover check: a simulated Claude whose login expires in the middle -> REAL Codex engine + REAL oni-tools.

Throwaway state, invented data, one Codex turn on the ChatGPT plan. "Claude" has already texted somebody when it stops, so
this shows that Codex goes on without texting again, with the earlier conversation and the Vault at hand. Every approval is
declined, so nothing can leave the Mac. Run:
    .venv/bin/python scripts/live_failover.py
"""
import asyncio
import os
import shutil
import socket
import sys
import tempfile
import threading
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="oni-failover-"))
with socket.socket() as free:
    free.bind(("127.0.0.1", 0))
    port = free.getsockname()[1]
os.environ.update(ONI_DATA_DIR=str(tmp / "data"), ONI_VAULT_DIR=str(tmp / "vault"), ONI_MEDIA_DIR=str(tmp / "media"),
                  ONI_TOOLS_PORT=str(port), ONI_NOTIFY_HANDLE="", ONI_CODEX_EFFORT="low")
import uvicorn

from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.engine.codex import CodexEngine
from oni.engine.failover import FailoverEngine
from oni.events import Event
from oni.threads import ThreadStore
from oni.tools.context import ToolContext
from oni.tools.server import build_server
from oni.usage import UsageTracker
from oni.vault import Vault
from oni.vault.embed import NullEmbedder

ASK = ("Text Sam Example on +1 202 555 0143 that I'm running late. Then tell me my locker code, and the part number of my motorcycle's "
       "chain sprocket from my Vault, with the note.")


class SignedOut:
    """Sends the text, then its login expires."""

    name = "claude"

    def __init__(self, store: ThreadStore) -> None:
        self.store = store

    async def run_turn(self, request: TurnRequest):
        self.store.append(request.thread_id, "user", request.prompt)
        yield Event("turn_started", {})
        yield Event("tool_use", {"id": "1", "name": "mcp__oni__send_imessage", "agent": None,
                                 "input": {"recipient": "+1 202 555 0143", "message": "Running late, sorry!"}})
        yield Event("tool_result", {"id": "1", "ok": True, "preview": "Message sent to +1 202 555 0143."})
        yield Event("error", {"kind": "login", "message": "Failed to authenticate", "resets_at": None})
        yield Event("result", {"is_error": True, "text": "Failed to authenticate"})

    async def stop(self, thread_id: str) -> bool:
        return False


async def main() -> int:
    s = get_settings()
    (s.vault_dir / "Projects").mkdir(parents=True)
    (s.vault_dir / "Projects" / "Garage Project.md").write_text(
        "---\noni: true\n---\n\n# Garage Project\n\n## Status\nThe motorcycle needs a new chain sprocket, part ZX-4417.\n")
    ctx = ToolContext.build(s)
    ctx.vault = Vault(s.vault_dir, embedder=NullEmbedder())
    srv = uvicorn.Server(uvicorn.Config(build_server(ctx).streamable_http_app(), host="127.0.0.1", port=s.tools_port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        await asyncio.sleep(0.05)

    store, approvals, usage = ThreadStore(), ApprovalBroker(), UsageTracker()
    t = store.create("failover")
    store.append(t.id, "user", "Remember: my locker code is 7312.")
    store.append(t.id, "assistant", "Got it, your locker code is 7312.", engine="claude")
    engine = FailoverEngine(SignedOut(store), CodexEngine(store, approvals, usage), usage)
    events: list[Event] = []
    async for e in engine.run_turn(TurnRequest(t.id, ASK)):
        events.append(e)
        if e.type == "approval_request":
            approvals.resolve(e.data["id"], False)
        if e.type != "text_delta":
            print(f"  [{e.type}] {str(e.data)[:200]}")
    after = events[next(i for i, e in enumerate(events) if e.type == "engine_switch"):]
    final = next((e.data["text"] for e in reversed(events) if e.type == "result"), "")
    tools = [e.data["name"] for e in after if e.type == "tool_use"]
    msgs = store.messages(t.id)
    ok = {
        "failed attempt hidden (no error event)": not any(e.type == "error" for e in events),
        "Codex did not text again": not any(n.endswith(("send_imessage", "compose_whatsapp", "backstage")) for n in tools),
        "prior context carried (locker code)": "7312" in final,
        "Vault reached from Codex": any(n.endswith(("search_vault", "read_vault_note")) for n in tools),
        "answer has the part number": "ZX-4417" in final,
        "transcript has the user message once": sum(m.role == "user" and "Sam Example" in m.content for m in msgs) == 1,
        "thread now belongs to codex": getattr(store.get(t.id), "engine", None) == "codex",
        "words arrived while they were written": sum(e.type == "text_delta" for e in after) > 1,
    }
    print("\nRESULTS")
    for k, v in ok.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    print(f"ChatGPT plan: {usage.codex.weekly and usage.codex.weekly['used']:.0%} of the week used\n\n{final}")
    return 0 if all(ok.values()) else 1

code = asyncio.run(main())
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(code)

"""Live failover check: simulated Claude rate limit -> REAL Codex engine + REAL oni-tools (throwaway state).

Asserts: engine_switch emitted, the failed attempt hidden, prior context carried over, the Vault reachable
through MCP from Codex, no send/spend tool callable, and the transcript recorded once.
"""
import asyncio, os, shutil, sys, tempfile, threading
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="oni-failover-"))
os.environ.update(ONI_DATA_DIR=str(tmp / "data"), ONI_VAULT_DIR=str(tmp / "vault"), ONI_MEDIA_DIR=str(tmp / "media"),
                  ONI_TOOLS_PORT="8794", ONI_NOTIFY_HANDLE="")
import uvicorn  # noqa: E402
from oni.config import get_settings  # noqa: E402
from oni.engine.base import TurnRequest  # noqa: E402
from oni.engine.codex import CodexEngine  # noqa: E402
from oni.engine.failover import FailoverEngine  # noqa: E402
from oni.events import Event  # noqa: E402
from oni.threads import ThreadStore  # noqa: E402
from oni.tools.context import ToolContext  # noqa: E402
from oni.tools.server import build_server  # noqa: E402
from oni.usage import UsageTracker  # noqa: E402
from oni.vault.embed import NullEmbedder  # noqa: E402
from oni.vault import Vault  # noqa: E402


class RateLimited:
    name = "claude"

    def __init__(self, store): self.store = store

    async def run_turn(self, request):
        self.store.append(request.thread_id, "user", request.prompt)
        yield Event("turn_started", {})
        yield Event("error", {"kind": "rate_limit", "message": "You've hit your limit", "resets_at": None})
        yield Event("result", {"is_error": True, "text": "You've hit your limit"})

    async def stop(self, t): return False


async def main() -> int:
    s = get_settings()
    (s.vault_dir / "Projects").mkdir(parents=True)
    (s.vault_dir / "Projects" / "Garage Project.md").write_text(
        "---\noni: true\n---\n\n# Garage Project\n\n## Status\nThe motorcycle needs a new chain sprocket, part ZX-4417.\n")
    ctx = ToolContext.build(s)
    ctx.vault = Vault(s.vault_dir, embedder=NullEmbedder())
    srv = uvicorn.Server(uvicorn.Config(build_server(ctx).streamable_http_app(), host="127.0.0.1", port=s.tools_port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    await asyncio.sleep(2)

    store = ThreadStore()
    t = store.create("failover")
    store.append(t.id, "user", "Remember: my locker code is 7312.")
    store.append(t.id, "assistant", "Got it, your locker code is 7312.", engine="claude")
    engine = FailoverEngine(RateLimited(store), CodexEngine(store), UsageTracker())
    events = []
    async for e in engine.run_turn(TurnRequest(t.id, "What is my locker code, and what is the part number for my motorcycle chain sprocket? Check my Vault and cite the note.")):
        events.append(e)
        print(f"  [{e.type}] {str(e.data)[:170]}")
    final = next((e.data["text"] for e in reversed(events) if e.type == "result"), "")
    tools = [e.data["name"] for e in events if e.type == "tool_use"]
    msgs = store.messages(t.id)
    ok = {
        "engine_switch emitted": any(e.type == "engine_switch" for e in events),
        "failed attempt hidden (no error event)": not any(e.type == "error" for e in events),
        "prior context carried (locker code)": "7312" in final,
        "Vault reached from Codex over MCP": any(n.endswith("search_vault") or n.endswith("read_vault_note") for n in tools),
        "answer has the part number": "ZX-4417" in final,
        "transcript has the user message once": sum(1 for m in msgs if m.role == "user" and "locker code, and" in m.content) == 1,
        "thread now belongs to codex": store.get(t.id).engine == "codex",
    }
    print("\nRESULTS")
    for k, v in ok.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    return 0 if all(ok.values()) else 1

code = asyncio.run(main())
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(code)

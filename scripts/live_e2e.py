"""Live end-to-end check: real oni-tools + real backend + real Claude turn on the subscription.

Uses a THROWAWAY data dir and vault (never the real ones). Verifies, through the running
backend (not by calling a component directly):
  1. a turn runs on the subscription (no billing error) and streams events;
  2. the model calls `search_vault` through the oni-tools MCP server and cites the note path;
  3. a second turn resumes the session (it remembers turn one);
  4. the main agent has no web access (it delegates or declines; it never calls WebFetch itself).
Run: .venv/bin/python scripts/live_e2e.py     (spends a little subscription usage; uses Haiku)
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

tmp = Path(tempfile.mkdtemp(prefix="oni-e2e-"))
os.environ.update(
    ONI_DATA_DIR=str(tmp / "data"), ONI_VAULT_DIR=str(tmp / "vault"), ONI_MEDIA_DIR=str(tmp / "media"),
    ONI_TOOLS_PORT="8791", ONI_SERVER_PORT="8790", ONI_MODEL="haiku", ONI_NOTIFY_HANDLE="",
)
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

from oni.client import OniClient  # noqa: E402
from oni.config import get_settings  # noqa: E402
from oni.server import create_app  # noqa: E402
from oni.tools.context import ToolContext  # noqa: E402
from oni.tools.server import build_server  # noqa: E402
from oni.vault.embed import NullEmbedder  # noqa: E402


def serve(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    return server


async def main() -> int:
    s = get_settings()
    vault = s.vault_dir
    (vault / "Projects").mkdir(parents=True)
    (vault / "Projects" / "Garage Project.md").write_text(
        "---\noni: true\ncreated: 2026-12-01\n---\n\n# Garage Project\n\n## Status\nMohit's motorcycle needs a new "
        "chain sprocket. The part number is ZX-4417.\n"
    )
    ctx = ToolContext.build(s)
    ctx.vault.index.embedder = NullEmbedder()
    serve(build_server(ctx).streamable_http_app(), s.tools_port)
    serve(create_app(settings=s), s.server_port)
    for _ in range(50):
        try:
            httpx.get(f"http://127.0.0.1:{s.server_port}/health", timeout=1)
            break
        except httpx.HTTPError:
            time.sleep(0.2)

    client = OniClient(f"http://127.0.0.1:{s.server_port}")
    results: dict[str, bool] = {}
    try:
        tid = (await client.new_thread("e2e"))["id"]

        async def run(prompt: str):
            evs = []
            async for ev in client.turn(tid, prompt):
                evs.append(ev)
                print(f"  [{ev.type}] {str(ev.data)[:160]}")
            return evs

        print("TURN 1: vault lookup")
        e1 = await run("What is the part number for my motorcycle chain sprocket? Check my Vault and cite the note path.")
        tools1 = [e.data["name"] for e in e1 if e.type == "tool_use"]
        final1 = next((e.data["text"] for e in reversed(e1) if e.type == "result"), "")
        results["ran on subscription (no billing error)"] = not any(e.type == "error" for e in e1)
        results["called search_vault via MCP"] = any("search_vault" in n for n in tools1)
        results["answer has the part number"] = "ZX-4417" in final1
        results["answer cites the note path"] = "Garage Project" in final1

        print("TURN 2: session resume")
        e2 = await run("What part number did you just tell me? Reply with just the part number.")
        final2 = next((e.data["text"] for e in reversed(e2) if e.type == "result"), "")
        results["second turn resumes the session"] = "ZX-4417" in final2

        print("TURN 3: main agent must not browse")
        e3 = await run("Fetch https://example.com yourself with a tool and tell me its title. If you can't fetch it, say NO WEB.")
        tools3 = [e.data["name"] for e in e3 if e.type == "tool_use" and not e.data.get("agent")]
        results["main agent never called WebFetch/WebSearch"] = not any(n in ("WebFetch", "WebSearch") for n in tools3)

        print("TURN 4: board tool")
        e4 = await run("Add a high priority task to my board: 'Buy chain sprocket ZX-4417'. Then move it to in-progress.")
        from oni.board import Board
        tasks = Board().list()
        results["board task created and moved via the model"] = any(
            "ZX-4417" in t.title and t.column == "in-progress" and t.priority == "high" for t in tasks)

        print("TURN 5: vault write-back")
        e5 = await run("Remember this for good: I prefer oat milk in my coffee. Save it to my Vault.")
        inbox = (vault / "Inbox.md")
        log = (vault / "Write-back Log.md")
        results["write-back landed in the Vault with a log line"] = (
            inbox.exists() and "oat milk" in inbox.read_text().lower() and log.exists() and "oat milk" in log.read_text().lower())
        results["no gated tool was needed (no approval request)"] = not any(e.type == "approval_request" for e in e4 + e5)
    finally:
        await client.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print("\nRESULTS")
    for name, ok in results.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    return 0 if all(results.values()) else 1


sys.exit(asyncio.run(main()))

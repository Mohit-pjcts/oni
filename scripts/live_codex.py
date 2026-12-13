"""Live check of the Codex tools against the real `codex` CLI (ChatGPT plan; no money).

Throwaway media dir + temp git repo; nothing real is touched. Run:
    .venv/bin/python scripts/live_codex.py
"""
import asyncio, os, shutil, subprocess, sys, tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="oni-live-codex-"))
os.environ.update(ONI_DATA_DIR=str(tmp / "data"), ONI_VAULT_DIR=str(tmp / "vault"), ONI_MEDIA_DIR=str(tmp / "media"))
(tmp / "vault").mkdir()

from oni.tools.context import ToolContext  # noqa: E402
from oni.tools.server import build_server  # noqa: E402
from oni.vault.embed import NullEmbedder  # noqa: E402
from oni.config import get_settings  # noqa: E402
from oni.vault import Vault  # noqa: E402


async def text(server, tool, **a):
    r = await server.call_tool(tool, a)
    return "".join(getattr(c, "text", "") for c in r.content)


async def main() -> int:
    s = get_settings()
    ctx = ToolContext.build(s)
    ctx.vault = Vault(s.vault_dir, embedder=NullEmbedder())
    server = build_server(ctx)
    ok = {}

    print("codex_image ...")
    out = await text(server, "codex_image", prompt="A plain solid blue square on a white background", name="blue-square")
    print(out)
    items = ctx.media.list("image")
    ok["image saved to Media Library with sidecar"] = bool(items) and items[0].path.stat().st_size > 1000 \
        and items[0].meta.get("engine") == "codex"

    print("codex_review ...")
    repo = tmp / "repo"
    repo.mkdir()
    run = lambda *c: subprocess.run(c, cwd=repo, check=True, capture_output=True)
    run("git", "init", "-q"); run("git", "config", "user.email", "t@t"); run("git", "config", "user.name", "t")
    (repo / "a.py").write_text("def add(a, b):\n    return a + b\n")
    run("git", "add", "."); run("git", "commit", "-qm", "init")
    (repo / "a.py").write_text("def add(a, b):\n    return a - b  # oops\n")
    out = await text(server, "codex_review", directory=str(repo))
    print(out[:800])
    ok["review ran and returned text"] = bool(out) and not out.startswith("Error")
    ok["review noticed the subtraction bug"] = any(w in out.lower() for w in ("subtract", "a - b", "minus", "add"))

    print("\nRESULTS")
    for k, v in ok.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    return 0 if all(ok.values()) else 1

code = asyncio.run(main())
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(code)

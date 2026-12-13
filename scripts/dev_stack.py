"""Run the whole Oni stack on THROWAWAY state (temp data dir + a seeded demo vault) for UI work and
live checks. Never touches ~/.oni or the real Vault.

    .venv/bin/python scripts/dev_stack.py            # backend :8790, oni-tools :8791, Haiku
    cd dashboard && VITE_ONI_API=http://127.0.0.1:8790 npm run dev
"""
import asyncio, os, shutil, tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="oni-dev-"))
os.environ.update(ONI_DATA_DIR=str(tmp / "data"), ONI_VAULT_DIR=str(tmp / "vault"), ONI_MEDIA_DIR=str(tmp / "media"),
                  ONI_TOOLS_PORT="8791", ONI_SERVER_PORT="8790", ONI_MODEL=os.environ.get("ONI_MODEL", "haiku"), ONI_NOTIFY_HANDLE="")
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

import uvicorn  # noqa: E402
from oni.config import get_settings  # noqa: E402
from oni.server import create_app  # noqa: E402
from oni.tools.context import ToolContext  # noqa: E402
from oni.tools.server import build_server  # noqa: E402


async def main() -> None:
    s = get_settings()
    (s.vault_dir / "Projects").mkdir(parents=True)
    (s.vault_dir / "Projects" / "Garage Project.md").write_text(
        "---\noni: true\n---\n\n# Garage Project\n\n## Status\nThe motorcycle needs a new chain sprocket, part ZX-4417.\n")
    ctx = ToolContext.build(s)
    tools = uvicorn.Server(uvicorn.Config(build_server(ctx).streamable_http_app(), host="127.0.0.1", port=s.tools_port, log_level="warning"))
    api = uvicorn.Server(uvicorn.Config(create_app(settings=s), host="127.0.0.1", port=s.server_port, log_level="warning"))
    print(f"dev stack up: backend http://127.0.0.1:{s.server_port}  tools :{s.tools_port}  state {tmp}", flush=True)
    await asyncio.gather(tools.serve(), api.serve())


try:
    asyncio.run(main())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

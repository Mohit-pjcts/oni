"""Start only a missing local Stage. The interactive start script kills a running panel."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import shutil
import sys
from pathlib import Path


def _alive(server_file: Path) -> bool:
    try:
        pid = int(json.loads(server_file.read_text())["pid"])
        if pid <= 0:
            return False
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return False
    return True


async def _listening(port: int) -> bool:
    try:
        _, writer = await asyncio.open_connection("127.0.0.1", port)
    except ConnectionRefusedError:
        return False
    writer.close()
    await writer.wait_closed()
    return True


async def _pids(command: str) -> list[int]:
    proc = await asyncio.create_subprocess_exec("/usr/bin/pgrep", "-U", str(os.getuid()), "-f", command, stdout=asyncio.subprocess.PIPE)
    out, _ = await proc.communicate()
    return [int(p) for p in out.split()]


async def start_if_absent(server_file: Path, port: int) -> bool:
    """Serialise starts across oni-tools and the server. Never kill, move ports or replace a listener."""
    default = Path(__file__).resolve().parents[3] / "stage"
    folder = Path(os.environ.get("STAGE_DIR", default)).expanduser()
    path = os.pathsep.join((str(Path.home() / ".bun/bin"), str(Path.home() / ".local/bin"), os.environ.get("PATH", "")))
    bun = shutil.which("bun", path=path)
    if not bun or not (folder / "src/main.ts").is_file():
        return False
    server_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with server_file.with_suffix(".start.lock").open("a") as lock:
        for _ in range(100):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(0.1)
        else:
            return False
        if await _listening(port):
            return True
        if _alive(server_file):
            return False
        # Stage loads its own .env. Its banner contains a bearer token and must never reach a log.
        env = {k: os.environ[k] for k in ("HOME", "USER", "LANG", "TMPDIR", "SHELL", "OVERLAY") if k in os.environ}
        env.update(PATH=path, PORT=str(port), STAGE_SERVER_FILE=str(server_file.absolute()))
        env.update({k: os.environ[k] for k in ("ONI_PARENT_PID", "ONI_URL") if k in os.environ})  # it ends with this Oni, and talks to it
        # The interactive launcher stops its driver when the panel exits. Start the helper
        # without replacing an existing daemon or touching the user's other sessions.
        if sys.platform == "darwin" and not os.environ.get("STAGE_NO_CUA_DAEMON") and shutil.which("cua-driver", path=path):
            before = await _pids("cua-driver serve")
            helper = await asyncio.create_subprocess_exec(
                "/usr/bin/open", "-g", "--env", "CUA_DRIVER_WINDOW_CHANGE_TIMEOUT_MS=300", "-a", "CuaDriver", "--args", "serve",
                env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await helper.wait()
            if not before:  # brought up here, so it goes with Stage; one that was there belongs to someone else
                for _ in range(20):
                    if started := await _pids("cua-driver serve"):
                        env["STAGE_STARTED_CUA"] = str(started[0])
                        break
                    await asyncio.sleep(0.1)
        proc = await asyncio.create_subprocess_exec(
            bun, "run", "src/main.ts", cwd=folder, env=env, start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        for _ in range(80):
            await asyncio.sleep(0.1)
            if proc.returncode is not None:
                return False
            if _alive(server_file) and await _listening(port):
                return True
    return False

"""What lives and dies with Oni: its tools server, and Stage with its overlay.

``oni-server`` is Oni. It starts the others, brings one back that has crashed, and takes them along when it stops. Each of them
also watches ``ONI_PARENT_PID`` and ends by itself when Oni is gone, so a killed or crashed Oni leaves nothing behind.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Self

from oni.config import Settings

log = logging.getLogger(__name__)

PARENT = "ONI_PARENT_PID"
LOOK_SECONDS = 3.0
LEAVE_SECONDS = 5.0  # a server with an open line to someone can wait for it for ever
TRIES, PAUSE_SECONDS = 3, 300.0  # one that keeps dying is left alone for a while


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def end_with_parent(every: float = 1.0) -> None:
    """In a child: stop as if asked to when the Oni that started it is gone. Without a parent (started by hand) nothing happens."""
    parent = int(os.environ.get(PARENT) or 0)
    if parent <= 1:
        return

    def watch() -> None:
        while _alive(parent):
            time.sleep(every)
        log.warning("Oni is gone: stopping")
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(LEAVE_SECONDS)
        os._exit(0)

    threading.Thread(target=watch, name="oni-parent", daemon=True).start()


class Member:
    """One of the family: how to see that it runs, and how to start it."""

    def __init__(self, name: str, runs: Callable[[], bool], start: Callable[[], None]) -> None:
        self.name, self.runs, self.start = name, runs, start
        self.starts: list[float] = []

    def look(self, now: float) -> None:
        if self.runs():
            return
        self.starts = [t for t in self.starts if now - t < PAUSE_SECONDS]
        if len(self.starts) >= TRIES:
            return
        self.starts.append(now)
        log.info("starting %s", self.name)
        try:
            self.start()
        except Exception:  # Oni itself works without it
            log.exception("%s did not start", self.name)


class Family:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.tools: subprocess.Popen[bytes] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.members = [Member("oni-tools", self._tools_run, self._start_tools)]
        # a second Oni with a data folder of its own (a test) must not take the user's only Stage
        if settings.data_dir == Path.home() / ".oni" and os.environ.get("ONI_STAGE", "on") != "off":
            self.members.append(Member("Stage", self._stage_runs, self._start_stage))

    # ---- the tools ----
    def _tools_run(self) -> bool:
        try:  # a connection, not a bind: that would be in the way of tools that are just starting
            socket.create_connection((self.settings.tools_host, self.settings.tools_port), timeout=1).close()
        except OSError:
            return False
        return True

    def _start_tools(self) -> None:
        if self.tools and self.tools.poll() is None:
            return  # still on its way up
        logs = Path.home() / "Library/Logs/Oni"
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / "oni-tools.log").open("ab") as out:
            self.tools = subprocess.Popen([str(Path(sys.executable).parent / "oni-tools")], stdin=subprocess.DEVNULL,
                                          stdout=out, stderr=out, start_new_session=True)

    # ---- Stage ----
    def _stage(self) -> dict[str, int]:
        from oni.tools.stage_tools import server_file

        try:
            found = json.loads(server_file().read_text())
            return {"port": int(found["port"]), "pid": int(found["pid"])}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _stage_runs(self) -> bool:
        found = self._stage()
        return bool(found) and _alive(found["pid"])

    def _start_stage(self) -> None:
        from oni.tools.stage_start import start_if_absent
        from oni.tools.stage_tools import server_file

        asyncio.run(start_if_absent(server_file(), 3000))

    # ---- all of them ----
    def __enter__(self) -> Self:
        os.environ[PARENT] = str(os.getpid())
        os.environ["ONI_URL"] = f"http://127.0.0.1:{self.settings.server_port}"

        def keep() -> None:
            while not self._stop.is_set():
                for member in self.members:
                    if not self._stop.is_set():
                        member.look(time.monotonic())
                self._stop.wait(LOOK_SECONDS)

        self._thread = threading.Thread(target=keep, name="oni-family", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(12)  # a start under way is finished first, or it would be missed below
        if self.tools and self.tools.poll() is None:
            self.tools.terminate()
            try:
                self.tools.wait(LEAVE_SECONDS)
            except subprocess.TimeoutExpired:
                self.tools.kill()
        # Stage and tools that an earlier part of this Oni started watch this process, and follow within a second

"""What several test files need: Oni's app over HTTP, its tools, engines that need no model, and Mohit's phone."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import httpx

from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.events import Event
from oni.media import MediaLibrary
from oni.notify import Notifier
from oni.spend import Ledger
from oni.threads import ThreadStore
from oni.tools.context import ToolContext
from oni.vault import Vault
from oni.vault.embed import NullEmbedder

HERE = "http://127.0.0.1"
TAILNET = "http://100.64.0.2"  # how the iPhone addresses the Mac


# macOS allows no sandbox in a sandbox, so where Oni tests a change to its own code these tests cannot run.
CAN_SANDBOX = Path("/usr/bin/sandbox-exec").exists() and subprocess.run(
    ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"], capture_output=True, check=False).returncode == 0


def client(app, base: str = HERE) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)


async def until(check, seconds: float = 5.0):
    """Wait for ``check()`` to be true and return what it gave."""
    for _ in range(int(seconds / 0.01)):
        if found := check():
            return found
        await asyncio.sleep(0.01)
    raise AssertionError("it never happened")


def alive(marker: str) -> bool:
    return subprocess.run(["/usr/bin/pgrep", "-f", marker], capture_output=True, check=False).returncode == 0


def make_ctx(tmp_path, sender=None, handle="me@example.com", monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setenv("ONI_NOTIFY_HANDLE", handle)
    settings = get_settings()
    sent = []

    def fake_sender(h, t):
        sent.append((h, t))
        return True, ""

    return ToolContext(
        settings=settings,
        vault=Vault(settings.vault_dir, embedder=NullEmbedder()),
        media=MediaLibrary(settings.media_dir),
        ledger=Ledger(),
        notifier=Notifier(settings, sender=sender or fake_sender),
    ), sent


async def call(server, tool, /, **args):
    result = await server.call_tool(tool, args)
    return "".join(getattr(c, "text", "") for c in result.content)


class FakeEngine:
    name = "fake"

    def __init__(self, delay=0.0):
        self.delay = delay
        self.stopped = []

    async def run_turn(self, request: TurnRequest):
        yield Event("turn_started", {"thread_id": request.thread_id})
        await asyncio.sleep(self.delay)
        yield Event("text", {"text": f"echo: {request.prompt}"})
        yield Event("result", {"text": f"echo: {request.prompt}", "is_error": False})

    async def stop(self, thread_id):
        self.stopped.append(thread_id)
        return True


class ScriptedEngine:
    """Answers a request with the events that ``script(request)`` gives."""

    name = "fake"

    def __init__(self, script):
        self.script, self.requests = script, []

    async def run_turn(self, request):
        self.requests.append(request)
        for e in self.script(request):
            yield e

    async def stop(self, thread_id):
        return False


class HangingEngine:
    """Replies like the real one; a prompt containing "hang" calls a tool and then never ends."""

    name = "fake"

    def __init__(self, threads: ThreadStore) -> None:
        self.threads, self.requests = threads, []
        self.release: dict[str, asyncio.Event] = {}

    async def run_turn(self, request):
        self.requests.append(request)
        yield Event("turn_started", {"thread_id": request.thread_id})
        if "hang" in request.prompt:
            yield Event("tool_use", {"id": "1", "name": "mcp__oni__send_imessage", "input": {}, "agent": None})
            yield Event("tool_use", {"id": "2", "name": "mcp__oni__search_vault", "input": {}, "agent": None})
            yield Event("tool_use", {"id": "3", "name": "mcp__oni__search_vault", "input": {}, "agent": None})
            gate = self.release[request.thread_id] = asyncio.Event()
            await gate.wait()
            yield Event("error", {"message": "stopped", "kind": "cancelled"})
            return
        if "break" in request.prompt:
            yield Event("error", {"message": "boom", "kind": "engine"})
            return
        self.threads.append(request.thread_id, "assistant", "re: " + request.prompt, reply_to=request.user_message_id)
        yield Event("result", {"text": "ok", "is_error": False})

    async def stop(self, thread_id):
        if thread_id not in self.release:
            return False
        self.release[thread_id].set()
        return True


class Phone:
    """Stands in for the Notifier. ``sent`` holds what went out, so nothing while ``ok`` is false."""

    configured = True

    def __init__(self, ok: bool = True) -> None:
        self.sent: list[str] = []
        self.ok = ok
        self.calls = 0

    def notify(self, text: str) -> str:
        self.calls += 1
        if not self.ok:
            return "Error: could not send the notification: Messages is not running"
        self.sent.append(text)
        return "Notified Mohit."

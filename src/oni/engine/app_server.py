"""A small client for ``codex app-server``: JSON-RPC, one message per line, over a child process's stdin and stdout.

One process serves one turn and is gone afterwards, so nothing of a turn can outlive it. Three things are decided here,
because every Codex session Oni starts needs them:

- **The ChatGPT plan pays, never an API key.** The keys are stripped from the child, and a turn starts only once the app
  server itself says the login is a ChatGPT one. A plan at its limit is refused too: going on would spend credits.
- **Nothing of Mohit's own Codex setup starts.** Their notify program, hooks, plugins, apps and MCP servers belong to
  their coding sessions. They are switched off on the command line; their config file is never written.
- **An item Oni did not offer ends the turn.** Codex has a shell and other tools of its own that would bypass Oni's gate.
  They are off, and if one ever shows up anyway (a new Codex version, say) the process is killed.

Checked against codex-cli 0.179.0.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import signal
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any, Protocol, Self
from urllib.parse import urlparse

from oni.config import BILLING_KEYS
from oni.engine.base import to_the_end
from oni.outage import ENGINE, LOGIN, RATE_LIMIT

log = logging.getLogger(__name__)

# With any of these in its environment Codex could bill per token, or send the conversation to another server.
CODEX_BILLING_KEYS = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL")
OFF = ("hooks", "plugins", "apps", "remote_plugin", "shell_tool", "unified_exec", "image_generation", "view_image", "multi_agent",
       "multi_agent_v2", "browser_use", "computer_use", "in_app_browser", "tool_suggest", "goals", "memories", "code_mode_host",
       "sleep_tool")
BASE_ARGS = ("-c", "notify=[]", *(word for feature in OFF for word in ("--disable", feature)))
REPLY_S = 45  # for the app server's own answers; a model's answer is waited for in ``turn``
QUIET_S = 300  # nothing at all from Codex for this long, with no tool of ours running, means it hangs
EXIT_S = 2  # to leave by itself: killed in the middle of renewing its login, Codex could sign Mohit out
MAX_LINE = 64 * 1024 * 1024  # a screenshot travels as one line

_LIMITS = {"usageLimitExceeded", "rateLimitExceeded", "sessionBudgetExceeded", "apiKeySpendLimitExceeded", "projectSpendLimitExceeded",
           "organizationSpendLimitExceeded", "gatewaySpendLimitExceeded"}


class CodexError(Exception):
    """A Codex turn that cannot go on. ``kind`` is an Oni error kind (:mod:`oni.outage`)."""

    def __init__(self, message: str, kind: str = ENGINE, resets_at: int | None = None) -> None:
        super().__init__(message)
        self.kind, self.resets_at = kind, resets_at


class Transport(Protocol):
    """The two pipes. Tests put a scripted server here."""

    async def send(self, line: str) -> None: ...
    def lines(self) -> AsyncIterator[str]: ...
    async def close(self) -> None: ...


Launch = Callable[[Iterable[str], Path], Awaitable[Transport]]


def _descendants(pid: int, table: str) -> list[int]:
    """Every process below ``pid`` in ``ps -axo pid=,ppid=`` output."""
    children: dict[int, list[int]] = {}
    for row in table.splitlines():
        child, parent = (int(n) for n in row.split()[:2])
        children.setdefault(parent, []).append(child)
    found, todo = [], [pid]
    while todo:
        todo += (kids := children.get(todo.pop(), []))
        found += kids
    return found


async def kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill a process started in its own session, and everything below it, also what moved to a session of its own."""
    below: list[int] = []
    with contextlib.suppress(OSError, ValueError):
        ps = await asyncio.create_subprocess_exec("/bin/ps", "-axo", "pid=,ppid=", stdout=asyncio.subprocess.PIPE)
        below = _descendants(proc.pid, (await ps.communicate())[0].decode())
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    for pid in below:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)
    if proc.returncode is None:
        await proc.wait()


class ProcessTransport:
    """The real app server."""

    def __init__(self, proc: asyncio.subprocess.Process) -> None:
        self.proc = proc

    @classmethod
    async def launch(cls, args: Iterable[str], cwd: Path) -> ProcessTransport:
        exe = shutil.which("codex")
        if not exe:
            raise CodexError("the `codex` CLI is not installed")
        env = {k: v for k, v in os.environ.items() if k not in (*CODEX_BILLING_KEYS, *BILLING_KEYS)}
        return cls(await asyncio.create_subprocess_exec(
            exe, "app-server", *BASE_ARGS, *args, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=MAX_LINE, start_new_session=True))

    async def send(self, line: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(line.encode() + b"\n")
        await self.proc.stdin.drain()

    async def lines(self) -> AsyncIterator[str]:
        assert self.proc.stdout is not None
        # A child it left behind can hold the pipe open, and then the end of a dead Codex would never show.
        ended = asyncio.create_task(self._sweep())
        try:
            async for raw in self.proc.stdout:
                yield raw.decode("utf-8", "replace")
        finally:
            ended.cancel()

    async def _sweep(self) -> None:
        while self.proc.returncode is None:  # ``wait()`` would wait for the pipes too
            await asyncio.sleep(0.2)
        await kill_tree(self.proc)

    async def close(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        try:
            await asyncio.wait_for(self.proc.wait(), EXIT_S)
        except TimeoutError:
            pass
        finally:
            await asyncio.shield(kill_tree(self.proc))


def _failure(error: dict[str, Any]) -> CodexError:
    """A turn's error in Oni's terms: is Codex at its limit, signed out, or just broken?"""
    info = error.get("codexErrorInfo")
    name, status = info, None
    if isinstance(info, dict) and info:
        name, detail = next(iter(info.items()))
        status = detail.get("httpStatusCode") if isinstance(detail, dict) else None
    message = str(error.get("message") or "Codex reported an error")
    if name in _LIMITS or status == 429:
        return CodexError(message, RATE_LIMIT)
    if name == "unauthorized" or status == 401:
        return CodexError(message, LOGIN)
    return CodexError(message)


def _part(record: Any, key: str) -> dict[str, Any]:
    found = record.get(key) if isinstance(record, dict) else None
    return found if isinstance(found, dict) else {}


def _full(window: dict[str, Any]) -> bool:
    used = window.get("usedPercent")
    return isinstance(used, (int, float)) and used >= 100


def _on_credits(limits: Any) -> bool:
    """True once the plan is used up and bought credits would pay for the rest. Without credits OpenAI itself stops."""
    if not _part(limits, "credits").get("hasCredits"):
        return False
    return bool(limits.get("rateLimitReachedType")) or any(_full(_part(limits, w)) for w in ("primary", "secondary"))


def _elsewhere(config: dict[str, Any]) -> str | None:
    """A server other than OpenAI's that Codex's config file sends the conversation to. The provider is still called
    "openai" then, so its name proves nothing."""
    for key in ("openai_base_url", "chatgpt_base_url"):
        if url := str(config.get(key) or ""):
            host = urlparse(url).hostname or ""
            if not url.startswith("https://") or not (host in ("openai.com", "chatgpt.com") or host.endswith((".openai.com", ".chatgpt.com"))):
                return url
    return None


class AppServer:
    """The conversation with one app server process. Use as ``async with await AppServer.start(...) as app``."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._replies: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._notes: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        self._answering: set[asyncio.Task[None]] = set()
        self._gone = False
        self._closing: asyncio.Task[None] | None = None
        self._reader = asyncio.create_task(self._read())
        self.on_tool: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None  # runs a tool Codex calls
        self.on_limits: Callable[[dict[str, Any]], None] = lambda limits: None
        self.model = "codex"
        self.tokens: dict[str, Any] = {}  # what its thread has used so far, as Codex counts it

    @classmethod
    async def start(cls, args: Iterable[str], cwd: Path, launch: Launch | None = None) -> AppServer:
        app = cls(await (launch or ProcessTransport.launch)(args, cwd))
        try:
            await app.request("initialize", {"clientInfo": {"name": "oni", "title": "Oni", "version": "2"},
                                             "capabilities": {"experimentalApi": True}})
            await app._send({"method": "initialized"})
        except BaseException:
            await app.close()
            raise
        return app

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    @property
    def gone(self) -> bool:
        return self._gone

    async def close(self) -> None:
        """End the process and everything it started, and any tool call still running for it. Always to the end."""
        if self._closing is None:
            self._gone = True
            for task in self._answering:  # now, not a moment later: a call that has not begun must not begin
                task.cancel()
            self._closing = asyncio.create_task(self._close())
        await to_the_end(self._closing)

    async def _close(self) -> None:
        await asyncio.gather(*self._answering, return_exceptions=True)
        await self._transport.close()
        self._reader.cancel()
        await asyncio.gather(self._reader, return_exceptions=True)
        self._end()

    # ---- messages -----------------------------------------------------------------------------------------------

    async def _send(self, message: dict[str, Any]) -> None:
        try:
            await self._transport.send(json.dumps(message))
        except (OSError, RuntimeError) as exc:
            raise CodexError("Codex stopped before finishing") from exc

    async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._gone:
            raise CodexError("Codex stopped before finishing")
        key = len(self._replies) + 1
        reply = self._replies[key] = asyncio.get_running_loop().create_future()
        await self._send({"id": key, "method": method, "params": params})
        try:
            message = await asyncio.wait_for(reply, REPLY_S)
        except TimeoutError:
            raise CodexError(f"Codex did not answer {method} within {REPLY_S} seconds") from None
        if isinstance(message.get("error"), dict):
            raise CodexError(f"Codex refused {method}: {message['error'].get('message')}")
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    async def _read(self) -> None:
        try:
            async for line in self._transport.lines():
                try:
                    message = json.loads(line)
                except ValueError:
                    message = None
                if isinstance(message, dict):
                    self._handle(message)
                elif line.strip():
                    log.warning("ignored a line from codex that is not a message")
        except (OSError, ValueError) as exc:  # ValueError: a line longer than MAX_LINE
            log.warning("lost the connection to codex: %s", type(exc).__name__)
        finally:
            self._end()

    def _end(self) -> None:
        """Nothing more will come: whoever waits must hear so now, not at a timeout."""
        self._gone = True
        for reply in self._replies.values():
            if not reply.done():
                reply.set_exception(CodexError("Codex stopped before finishing"))
                reply.exception()  # seen: nobody may be waiting for this one any more
        self._notes.put_nowait(None)

    def _handle(self, message: dict[str, Any]) -> None:
        method, key = message.get("method"), message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        assert isinstance(params, dict)
        if isinstance(method, str) and key is not None:
            task = asyncio.create_task(self._answer(key, method, params))
            self._answering.add(task)
            task.add_done_callback(self._answering.discard)
        elif isinstance(method, str):
            if method == "account/rateLimits/updated" and isinstance(params.get("rateLimits"), dict):
                self._limits_seen(params["rateLimits"])
            elif method == "thread/tokenUsage/updated" and isinstance(used := (params.get("tokenUsage") or {}).get("total"), dict):
                self.tokens = used
            self._notes.put_nowait((method, params))
        elif isinstance(key, int) and (reply := self._replies.get(key)) is not None and not reply.done():
            reply.set_result(message)

    async def _answer(self, key: Any, method: str, params: dict[str, Any]) -> None:
        """Codex asks for something: our tools are run, anything else (its own approvals, logins, forms) is refused."""
        if method == "item/tool/call" and self.on_tool is not None:
            try:
                reply: dict[str, Any] = {"result": await self.on_tool(params)}
            except Exception as exc:
                log.exception("a tool call from codex failed")
                reply = {"result": {"success": False, "contentItems": [{"type": "inputText", "text": f"Error: {exc or type(exc).__name__}"}]}}
        else:
            log.warning("refused codex's request %s", method)
            reply = {"error": {"code": -32601, "message": "Oni does not offer this"}}
        with contextlib.suppress(CodexError):
            await self._send({"id": key} | reply)

    def _limits_seen(self, limits: dict[str, Any]) -> None:
        """Keep the books. A field of an unexpected kind in there must not cost Mohit an answer."""
        try:
            self.on_limits(limits)
        except Exception:
            log.warning("could not read codex's limits", exc_info=True)

    # ---- the account --------------------------------------------------------------------------------------------

    async def check_plan(self, look: bool = True) -> None:
        """Raise unless a ChatGPT plan with something left on it will pay for this turn. ``look`` asks OpenAI how much is
        left, which takes two seconds: not needed when it said a moment ago that there is plenty."""
        account, limits, config = await asyncio.gather(
            self.request("account/read", {}), self._limits() if look else asyncio.sleep(0, {}), self.request("config/read", {"includeLayers": False}))
        login = account.get("account")
        if not isinstance(login, dict):
            raise CodexError("Codex is signed out: run `codex login` on the Mac", LOGIN)
        if login.get("type") != "chatgpt":
            raise CodexError(f"Codex is signed in with {login.get('type')}, not a ChatGPT plan. Stopping to avoid pay-per-token billing.", "billing")
        if url := _elsewhere(_part(config, "config")):
            raise CodexError(f"Codex's config file sends conversations to {url}, not to the ChatGPT plan", "billing")
        windows = limits.get("rateLimits")
        if isinstance(windows, dict):
            self._limits_seen(windows)
            full = [w for w in (_part(windows, "primary"), _part(windows, "secondary")) if _full(w)]
            if full or windows.get("rateLimitReachedType") or limits.get("ordinaryUsageAllowed") is False:
                resets = [int(w["resetsAt"]) for w in full if isinstance(w.get("resetsAt"), (int, float))]
                raise CodexError("Codex has reached its usage limit", RATE_LIMIT, max(resets, default=None))

    async def _limits(self) -> dict[str, Any]:
        """The plan's windows, or nothing: a failed look must not stop a turn the plan may well cover."""
        try:
            return await self.request("account/rateLimits/read", {})
        except CodexError as exc:
            log.info("could not read codex's limits: %s", exc)
            return {}

    # ---- a turn -------------------------------------------------------------------------------------------------

    async def thread(self, params: dict[str, Any]) -> str:
        """Start a throwaway thread and return its id."""
        started = await self.request("thread/start", {"ephemeral": True, "environments": [], **params})
        if started.get("modelProvider") != "openai":  # a provider from the config file would bill somebody else
            raise CodexError(f"Codex would use the provider {started.get('modelProvider')}, not the ChatGPT plan", "billing")
        thread = started.get("thread")
        if not isinstance(thread, dict) or not isinstance(thread.get("id"), str):
            raise CodexError("Codex did not start a thread")
        self.model = str(started.get("model") or self.model)
        return thread["id"]

    async def turn(self, thread_id: str, text: str, items: set[str], effort: str | None = None,
                   model: str | None = None, pictures: Iterable[str] = ()) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Run one turn and yield its notifications. Ends when the turn is complete and raises CodexError when it fails.
        ``items`` are the kinds of item this session may produce; any other kind means Codex used something Oni did not give.
        ``pictures`` are ``data:`` addresses."""
        params: dict[str, Any] = {"threadId": thread_id, "input": [{"type": "text", "text": text}, *({"type": "image", "url": p} for p in pictures)]}
        params |= {k: v for k, v in (("effort", effort), ("model", model)) if v}
        await self.request("turn/start", params)
        while True:
            try:
                note = await asyncio.wait_for(self._notes.get(), QUIET_S)
            except TimeoutError:
                if self._answering:  # a tool of ours is running, or waits for Mohit's click
                    continue
                raise CodexError(f"Codex went quiet for {QUIET_S // 60} minutes") from None
            if note is None:
                raise CodexError("Codex stopped before finishing")
            method, body = note
            if method in ("item/started", "item/completed"):
                item = body.get("item")
                kind = item.get("type") if isinstance(item, dict) else None
                if kind not in items:
                    raise CodexError(f"Codex tried to use something Oni did not give it ({kind}), so the turn was stopped")
            elif method == "account/rateLimits/updated" and _on_credits(body.get("rateLimits")):
                raise CodexError("Codex has reached its usage limit", RATE_LIMIT)
            elif method == "error" and not body.get("willRetry"):
                raise _failure(body.get("error") or {})
            elif method == "turn/completed":
                turn = body.get("turn") or {}
                if turn.get("status") != "completed":
                    raise _failure(turn.get("error") or {"message": f"Codex ended the turn as {turn.get('status')}"})
                return
            yield method, body


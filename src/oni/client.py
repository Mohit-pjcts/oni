"""HTTP client for the Oni backend, used by ``oni chat`` (and importable by scripts/tests)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from oni.events import Event


async def parse_sse(lines: AsyncIterator[str]) -> AsyncIterator[Event]:
    """Parse an SSE line stream into :class:`Event` objects (ignores comments/pings)."""
    name: str | None = None
    data: list[str] = []
    async for raw in lines:
        line = raw.rstrip("\r\n")
        if line == "":
            if name and data:
                payload = json.loads("\n".join(data))
                yield Event(name, payload.get("data", {}), payload.get("ts", 0.0))  # type: ignore[arg-type]
            name, data = None, []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())


class OniClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=httpx.Timeout(None, connect=5))

    async def close(self) -> None:
        await self._http.aclose()

    async def health(self) -> dict[str, Any]:
        r = await self._http.get("/health")
        r.raise_for_status()
        return r.json()

    async def threads(self) -> list[dict[str, Any]]:
        r = await self._http.get("/threads")
        r.raise_for_status()
        return r.json()

    async def new_thread(self, title: str = "New thread") -> dict[str, Any]:
        r = await self._http.post("/threads", json={"title": title})
        r.raise_for_status()
        return r.json()

    async def turn(self, thread_id: str, prompt: str, model: str | None = None) -> AsyncIterator[Event]:
        body = {"prompt": prompt, **({"model": model} if model else {})}
        async with self._http.stream("POST", f"/threads/{thread_id}/turns", json=body) as r:
            if r.status_code == 409:
                raise RuntimeError("a turn is already running on this thread")
            r.raise_for_status()
            async for event in parse_sse(r.aiter_lines()):
                yield event

    async def stream_turn(self, prompt: str, model: str | None = None, space: str | None = None) -> AsyncIterator[Event]:
        async with self._http.stream("POST", "/stream/cli", params={"space": space} if space else {},
                                     json={"prompt": prompt, "model": model}) as response:
            response.raise_for_status()
            async for event in parse_sse(response.aiter_lines()):
                yield event

    async def stop_message(self, message_id: int) -> None:
        response = await self._http.post(f"/stream/{message_id}/stop")
        response.raise_for_status()

    async def answer(self, approval_id: str, approved: bool) -> None:
        r = await self._http.post(f"/approvals/{approval_id}", json={"approved": approved})
        r.raise_for_status()

    async def stop(self, thread_id: str) -> None:
        await self._http.post(f"/threads/{thread_id}/stop")

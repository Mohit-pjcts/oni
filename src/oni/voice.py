"""Realtime voice (PLAN decision 11): ElevenLabs' fast agent talks, Oni does the work as the client tool ``ask_oni``.

This module is the Mac-side half: it mints a SIGNED conversation URL (the agent has auth on, so nothing can start a
conversation without it, and only this backend holds the API key) and refuses to when credits are low (decision 19,
fail closed, never overage). The browser opens the realtime session itself; ``ask_oni`` comes back to the loopback
backend, so there is no public endpoint. Credit arithmetic is ElevenLabs' (per-minute for agents), so the floor is a
conservative guess, tunable with ``ONI_VOICE_MIN_CREDITS``.
"""

from __future__ import annotations

import os

import httpx

from oni import caps
from oni.config import get_settings

API = "https://api.elevenlabs.io/v1"
DEFAULT_MIN_CREDITS = 3000  # about two minutes of conversation with headroom; below this the session is refused


class VoiceError(Exception):
    """A refusal or provider failure, phrased for Mohit."""


def _headers() -> dict[str, str]:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        raise VoiceError("ELEVENLABS_API_KEY is not set in Oni's .env.")
    return {"xi-api-key": key}


async def credits_left(transport: httpx.AsyncBaseTransport | None = None) -> int:
    async with httpx.AsyncClient(transport=transport, timeout=20) as c:
        r = await c.get(f"{API}/user/subscription", headers=_headers())
    if r.status_code != 200:
        raise VoiceError(f"ElevenLabs refused the balance check ({r.status_code}).")
    d = r.json()
    return int(d["character_limit"]) - int(d["character_count"])


def floor() -> int:
    """Talk does not start below this. With the reserve switched off it runs to the last credit, never into overage."""
    if not caps.on(get_settings().data_dir, "elevenlabs"):
        return 1
    return int(os.environ.get("ONI_VOICE_MIN_CREDITS", DEFAULT_MIN_CREDITS))


async def start_session(transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """Check credits, then return ``{signed_url, credits_left, agent_id}`` for the browser to open."""
    agent = os.environ.get("ELEVENLABS_AGENT_ID", "").strip()
    if not agent:
        raise VoiceError("No voice agent yet: run scripts/create_voice_agent.py.")
    left = await credits_left(transport)
    if left < floor():
        raise VoiceError(f"Not enough ElevenLabs credits left for a voice session ({left} < {floor()}). Oni never uses overage.")
    async with httpx.AsyncClient(transport=transport, timeout=20) as c:
        r = await c.get(f"{API}/convai/conversation/get-signed-url", params={"agent_id": agent}, headers=_headers())
    if r.status_code != 200:
        raise VoiceError(f"ElevenLabs would not open a session ({r.status_code}).")
    return {"signed_url": r.json()["signed_url"], "credits_left": left, "agent_id": agent}

"""ElevenLabs media tools: speech, sound effects, music, transcription (PLAN decisions 10, 19).

Starter plan, **included credits only, never overage** (fail closed): every paid call first reads the
live balance (``/v1/user/subscription``) and refuses when the estimate would dip into a reserve
(``KEEP_CREDITS``, so spoken replies keep working), then reads the balance again afterwards and
reports it. No call is retried (a retry would be a second charge). Outputs go to the Media Library.

Credit estimates are conservative planning numbers, not billing facts; the post-call balance in the
reply is the truth. The API key lives only in the Mac's ``.env`` and is never returned or logged.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
from mcp.server.mcpserver import MCPServer

from oni import caps, pronunciation
from oni.config import get_settings
from oni.tools.context import ToolContext

API = "https://api.elevenlabs.io/v1"
DEFAULT_VOICE = "Xb7hH8MSUJpSbSDYk0k2"  # Alice, the voice v1 uses
TTS_MODEL = "eleven_flash_v2_5"
OUTPUT_FORMAT = "mp3_44100_128"
KEEP_CREDITS = 300
MAX_TTS_CHARS = 5000
TIMEOUT_S = 120.0

SFX_CREDITS_PER_SECOND = 40  # planning estimate; duration is capped below
SFX_AUTO_CREDITS = 200
MUSIC_CREDITS_PER_MINUTE = 1000  # UNVERIFIED planning estimate, deliberately high


def held_back() -> int:
    """The reserve, or nothing while Mohit has it switched off. Then only what the plan still includes can be used."""
    return KEEP_CREDITS if caps.on(get_settings().data_dir, "elevenlabs") else 0


class ElevenLabsError(Exception):
    """A refusal or API failure, phrased for the model to read."""


def _key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        raise ElevenLabsError("ELEVENLABS_API_KEY is not set in Oni's .env.")
    return key


class ElevenLabs:
    """Thin async client. One instance per tool-server; takes an httpx transport for tests."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=TIMEOUT_S)

    async def credits_remaining(self) -> int:
        async with self._client() as c:
            r = await c.get(f"{API}/user/subscription", headers={"xi-api-key": _key()})
        if r.status_code != 200:
            raise ElevenLabsError(f"Could not read the ElevenLabs balance ({r.status_code}).")
        d = r.json()
        return int(d["character_limit"]) - int(d["character_count"])

    async def guard(self, estimate: int) -> int:
        """Fail closed: refuse unless the estimate fits above the reserve. Returns the balance."""
        left = await self.credits_remaining()
        if left - estimate < (kept := held_back()):
            raise ElevenLabsError(
                f"Not enough ElevenLabs credits: {left} left, this needs about {estimate}, and "
                f"{kept} are held back for spoken replies. Overage is never used."
            )
        return left

    async def post_audio(self, path: str, *, json: dict, params: dict | None = None) -> bytes:
        async with self._client() as c:
            r = await c.post(f"{API}{path}", headers={"xi-api-key": _key()}, params=params, json=json)
        if r.status_code != 200:
            raise ElevenLabsError(f"ElevenLabs {r.status_code}: {r.text[:200]}")
        return r.content

    async def transcribe(self, audio: Path) -> dict:
        async with self._client() as c:
            r = await c.post(
                f"{API}/speech-to-text", headers={"xi-api-key": _key()},
                data={"model_id": "scribe_v1"}, files={"file": (audio.name, audio.read_bytes())},
            )
        if r.status_code != 200:
            raise ElevenLabsError(f"ElevenLabs {r.status_code}: {r.text[:200]}")
        return r.json()


def register(server: MCPServer, ctx: ToolContext) -> None:
    api: ElevenLabs = ctx.extras.get("elevenlabs") or ElevenLabs(ctx.extras.get("http_transport"))

    async def _finish(kind: str, label: str, audio: bytes, **meta) -> str:
        try:
            left = await api.credits_remaining()
        except ElevenLabsError:
            left = None
        item = ctx.media.save_bytes(kind, label, "mp3", audio, engine="elevenlabs", credits_left=left, **meta)
        tail = f" ElevenLabs credits left: {left}." if left is not None else ""
        return f"Saved to the Media Library: {item.path}.{tail}"

    @server.tool()
    async def elevenlabs_credits() -> str:
        """How many ElevenLabs credits are left this month (Oni only ever uses included credits)."""
        try:
            return f"{await api.credits_remaining()} ElevenLabs credits left (reserve held back: {held_back()})."
        except ElevenLabsError as e:
            return f"Error: {e}"

    @server.tool()
    async def elevenlabs_speech(text: str, voice_id: str = "", name: str = "") -> str:
        """Turn text into a spoken audio file (voiceover). Saved to the Media Library. Costs about one
        credit per character; refuses when credits run low. Default voice is Alice."""
        text = text.strip()
        if not text:
            return "Error: no text."
        if len(text) > MAX_TTS_CHARS:
            return f"Error: text is {len(text)} characters; the limit per call is {MAX_TTS_CHARS}. Split it."
        try:
            await api.guard(len(text))
            audio = await api.post_audio(
                f"/text-to-speech/{voice_id or DEFAULT_VOICE}",
                json=pronunciation.apply(text, {"text": text, "model_id": TTS_MODEL}), params={"output_format": OUTPUT_FORMAT},
            )
            return await _finish("audio", name or text, audio, prompt=text, voice_id=voice_id or DEFAULT_VOICE)
        except ElevenLabsError as e:
            return f"Error: {e}"

    @server.tool()
    async def elevenlabs_sound_effect(description: str, seconds: float = 0, name: str = "") -> str:
        """Generate a sound effect from a text description ("rain on a tin roof"). `seconds` is 0.5-22,
        or 0 to let ElevenLabs choose. Saved to the Media Library."""
        if not description.strip():
            return "Error: no description."
        if seconds and not 0.5 <= seconds <= 22:
            return "Error: seconds must be between 0.5 and 22 (or 0 for automatic)."
        body: dict = {"text": description}
        if seconds:
            body["duration_seconds"] = seconds
        est = int(seconds * SFX_CREDITS_PER_SECOND) if seconds else SFX_AUTO_CREDITS
        try:
            await api.guard(est)
            audio = await api.post_audio("/sound-generation", json=body)
            return await _finish("audio", name or description, audio, prompt=description, seconds=seconds or None)
        except ElevenLabsError as e:
            return f"Error: {e}"

    @server.tool()
    async def elevenlabs_music(prompt: str, seconds: int = 30, name: str = "") -> str:
        """Compose a music track from a text prompt (10-120 seconds). Expensive in credits; refuses when
        credits run low. Saved to the Media Library."""
        if not prompt.strip():
            return "Error: no prompt."
        if not 10 <= seconds <= 120:
            return "Error: seconds must be between 10 and 120."
        est = int(seconds / 60 * MUSIC_CREDITS_PER_MINUTE)
        try:
            await api.guard(est)
            audio = await api.post_audio("/music", json={"prompt": prompt, "music_length_ms": seconds * 1000})
            return await _finish("audio", name or prompt, audio, prompt=prompt, seconds=seconds)
        except ElevenLabsError as e:
            return f"Error: {e}"

    @server.tool()
    async def elevenlabs_transcribe(path: str) -> str:
        """Transcribe an audio or video file with ElevenLabs Scribe (any language). Returns the text.
        For fully local, free transcription of short clips Oni's mlx-whisper path is also available."""
        p = Path(path).expanduser()
        if not p.is_file():
            return f"Error: file not found: {path}"
        try:
            await api.guard(0)
            data = await api.transcribe(p)
        except ElevenLabsError as e:
            return f"Error: {e}"
        lang = data.get("language_code")
        return (f"[language: {lang}]\n" if lang else "") + (data.get("text") or "(no speech found)")

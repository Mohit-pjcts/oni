"""HTTP API for the ways to reach Oni besides the dashboard: Talk, the iPhone's Shortcuts and the terminal.

Each one hands its message to the Stream and turns the events that follow into what that channel can show.
"""

from __future__ import annotations

import asyncio
import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from oni.approvals import ApprovalBroker
from oni.local_only import LOCAL
from oni.phone import PHONE_MARKER, PhoneStore
from oni.spaces import SpaceRegistry
from oni.stream import SpaceStream
from oni.thread_routes import NewTurn, sse
from oni.threads import ThreadStore
from oni.voice import VoiceError, credits_left, floor, start_session

# Appended to what the voice agent passes on: the answer is read aloud, so no markdown and no long lists.
VOICE_HINT = (
    "\n\n(This will be read aloud: answer in at most three plain spoken sentences, no markdown, no lists. "
    "Look facts about Mohit up fresh in the Vault, do not repeat earlier answers from this conversation, they may be "
    "out of date. Use at most one search and one read so you answer quickly.)"
)


class VoiceAsk(BaseModel):
    request: str
    timeout_s: float = 55.0


class HotkeyTurn(BaseModel):
    """What was said while holding Stage's talk key. Stage also sends the window's title, which a web page can write: not read."""

    text: str
    app: str | None = None


class PhoneTurn(BaseModel):
    message: str
    thread_id: str | None = None
    location: str | None = None


class HealthSync(BaseModel):
    content: str


def build_channel_router(stream: SpaceStream, threads: ThreadStore, approvals: ApprovalBroker, spaces: SpaceRegistry,
                         phone: PhoneStore) -> APIRouter:
    api = APIRouter()

    # ---- realtime voice (loopback-only: mints a signed URL, runs ask_oni) --------------------
    @api.get("/voice/session", dependencies=LOCAL)
    async def voice_session(request: Request):
        try:
            return await start_session(request.app.state.voice_http)
        except VoiceError as exc:
            raise HTTPException(503, str(exc)) from exc

    @api.get("/voice/credits", dependencies=LOCAL)
    async def voice_credits(request: Request):
        """Polled by the Voice tab during a call: is the balance still above the floor?"""
        try:
            left = await credits_left(request.app.state.voice_http)
        except VoiceError as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"credits_left": left, "floor": floor(), "low": left < floor()}

    @api.post("/voice/ask", dependencies=LOCAL)
    async def voice_ask(body: VoiceAsk):
        """The agent's ``ask_oni`` client tool: run the request as a normal Oni turn and hand back a short spoken answer."""
        request = body.request.strip().removesuffix(VOICE_HINT).strip()
        if not request:
            raise HTTPException(422, "empty request")

        async def finish() -> str:
            async for ev in stream.submit_and_follow(request, "talk", prompt=request + VOICE_HINT,
                                                     model=os.environ.get("ONI_VOICE_MODEL") or None):
                if ev.type == "approval_request":
                    return "That needs your approval. Please look at the screen."
                if ev.type == "result":
                    return (ev.data.get("text") or "Done.").strip()
                if ev.type == "error":
                    return f"That failed: {ev.data.get('message', 'unknown error')}"
            return "Done."

        try:
            text = await asyncio.wait_for(finish(), timeout=body.timeout_s)
        except TimeoutError:
            return {"text": "That is taking a while. It is still running; check the screen."}
        return {"text": text[:1500]}

    # ---- Stage's talk key ----------------------------------------------------------------------
    hotkey: dict[str, int] = {}  # the message that is being answered, so "stop" can end it

    @api.post("/hotkey/turn", dependencies=LOCAL)
    async def hotkey_turn(body: HotkeyTurn):
        """Everything said to Stage that is not a plain order for the screen: a normal turn, answered in a few spoken words."""
        text = body.text.strip()
        if not text:
            raise HTTPException(422, "empty request")
        app = " ".join((body.app or "").split())[:60]
        where = f"\n\n(Said while holding Stage's talk key{f', with {app} in front' if app else ''}.)"
        async for ev in stream.submit_and_follow(text, "talk", prompt=text + where + VOICE_HINT,
                                                 model=os.environ.get("ONI_VOICE_MODEL") or None):
            if ev.type == "submitted":
                hotkey["message"] = ev.data["message_id"]
            elif ev.type == "approval_request":
                return {"type": "message", "content": "That needs your approval. Please look at Oni."}
            elif ev.type == "result":
                return {"type": "message", "content": (ev.data.get("text") or "Done.").strip()}
            elif ev.type == "error":
                return {"type": "error", "content": f"That failed: {ev.data.get('message', 'unknown error')}"}
        return {"type": "message", "content": "Done."}

    @api.post("/hotkey/stop", dependencies=LOCAL)
    async def hotkey_stop():
        return await stop_message(hotkey["message"]) if "message" in hotkey else {"stopped": False}

    # ---- phone channel (iPhone Shortcuts). Open on the tailnet like the rest of the Mac API (ADR 0005). ----
    @api.post("/phone/turn")
    async def phone_turn(body: PhoneTurn):
        """One non-streaming turn for an Action Button / Share Sheet Shortcut: returns the reply plus any
        ``phone_actions`` for the Shortcut to execute locally. Text-only gates cannot be answered from a
        Shortcut, so an approval request is declined and reported (v1 behaviour)."""
        if not body.message.strip():
            raise HTTPException(422, "empty message")
        thread_id = None
        message = PHONE_MARKER + "\n\n" + body.message
        if body.location:
            message += f"\n\n[Current location, from the phone: {body.location}]"
        reply, actions, held, error = "", [], [], None
        async for ev in stream.submit_and_follow(body.message, "phone", prompt=message):
            if ev.type == "submitted":
                mid = ev.data["message_id"]
            elif ev.type == "phone_action":
                actions.append(ev.data)
            elif ev.type == "approval_request":
                held.append(ev.data["tool"].removeprefix("mcp__oni__"))
                approvals.resolve(ev.data["id"], False)
            elif ev.type == "result":
                reply = ev.data.get("text", "")
            elif ev.type == "error":
                error = ev.data.get("message")
        if stored := threads.message(mid):
            thread_id = stored.thread_id
        if held and not reply:
            reply = f"I held back {', '.join(sorted(set(held)))}: it needs your approval, which only works on the Mac or in the Oni app."
        return {"type": "error" if error and not reply else "message", "content": reply or (error or ""),
                "phone_actions": actions, "thread_id": thread_id}

    @api.post("/phone/health-sync")
    async def phone_health_sync(body: HealthSync):
        snap = phone.save("health", body.content)
        return {"kind": snap.kind, "synced_at": snap.synced_at}

    # ---- the terminal ------------------------------------------------------------------------
    @api.post("/stream/cli", dependencies=LOCAL)
    async def cli_turn(body: NewTurn, space: str | None = None):
        if not body.prompt.strip():
            raise HTTPException(422, "empty message")
        if space and space != "none" and not spaces.get(space):
            raise HTTPException(404, "unknown Space")
        return sse(stream.submit_and_follow(body.prompt, "cli", model=body.model, pinned=space))

    @api.post("/stream/{message_id}/stop", dependencies=LOCAL)
    async def stop_message(message_id: int):
        if stream.cancel_queued(message_id):
            threads.delete_message(message_id)
            return {"stopped": True}
        for space, running in stream.running().items():
            if running["message_id"] == message_id:
                return {"stopped": await stream.stop(space)}
        return {"stopped": False}

    return api

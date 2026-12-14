"""Create (or update) Oni's ElevenLabs realtime voice agent and record its id in .env (PLAN decision 11).

    .venv/bin/python scripts/create_voice_agent.py [--voice-id ID]

The agent is a FAST TALKER: it handles small talk itself and hands everything real (Vault lookups, calendar, actions) to
Oni through the client tool `ask_oni`, which runs in the dashboard (loopback), not on a public URL. Authentication is on,
so a conversation can only start from a signed URL, which only Oni's backend (holding the API key) can mint. Idempotent:
if ELEVENLABS_AGENT_ID is set it PATCHes that agent. Prints no secrets; the agent id is not one.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

ENV = Path(__file__).resolve().parents[1] / ".env"
API = "https://api.elevenlabs.io/v1/convai/agents"
VOICE = "r1KmysJdVYZjJCm4mL3b"  # Jessica (playful, bright, warm; American), chosen by Mohit. Was jP5jSWhfXz3nfQENMtf4 (calm British).
# Pinned on purpose: left unset ElevenLabs picks a default (it picked deepseek-v41-flash), and this LLM reads Oni's
# spoken answers, which can contain Vault content. Fast + Anthropic (the same provider as the rest of Oni).
LLM = "claude-haiku-5-5"

PROMPT = """You are Oni, Mohit's personal assistant, speaking out loud. Keep every reply short: one or two sentences, plain speech, no lists, no markdown.

You are the fast voice. You do not know Mohit's notes, calendar, email or files, and you cannot act on anything yourself. For ANYTHING that needs real information or an action (his notes, courses, people, plans, schedule, files, sending or changing anything, searching the web), call the tool ask_oni with the request in full, in Mohit's own words, then say the answer it returns in a sentence or two. Never guess or invent facts about him.

While ask_oni works, say one short natural phrase first (for example "Let me check.") so there is no silence. If it says something is waiting for his approval on screen, tell him to look at the screen. If it fails, say so plainly. Small talk and simple questions you can answer yourself. If Mohit says goodbye, say a brief goodbye and stop."""

TOOL = {
    "type": "client", "name": "ask_oni", "expects_response": True, "response_timeout_secs": 60,
    "description": "Ask Oni (the full assistant with access to Mohit's Vault, calendar, files and tools) to answer a question or do a task. Pass Mohit's request in full. Returns Oni's short answer.",
    "parameters": {"type": "object", "required": ["request"],
                   "properties": {"request": {"type": "string", "description": "Mohit's request, in his own words, with all the details he gave."}}},
}


def body(voice_id: str, dictionary: dict | None = None) -> dict:
    tts: dict = {"voice_id": voice_id, "model_id": "eleven_flash_v2", "speed": 1.0, "agent_output_audio_format": "pcm_44100"}
    if dictionary:  # how Mohit's name is said (scripts/create_pronunciation_dictionary.py); flash_v2 applies its phoneme rules
        tts["pronunciation_dictionary_locators"] = [dictionary]
    return {
        "name": "Oni",
        "conversation_config": {
            "agent": {"first_message": "Hey Mohit, Oni here. What do you need?", "language": "en",
                      "prompt": {"prompt": PROMPT, "llm": LLM, "tools": [TOOL]}},
            # 44.1 kHz output: the default (16 kHz) sounds thin/uncrisp. speed 1.0: 1.1 felt too fast with the Jessica voice (STEPS 31).
            "tts": tts,
            "conversation": {"max_duration_seconds": 600},
            # Respond sooner: "normal" eagerness plus no speculative generation felt slow.
            "turn": {"turn_eagerness": "eager", "speculative_turn": True},
        },
        "platform_settings": {"auth": {"enable_auth": True}},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice-id", default=VOICE)
    a = ap.parse_args()
    env = dotenv_values(ENV)
    headers = {"xi-api-key": env.get("ELEVENLABS_API_KEY", "")}
    if not headers["xi-api-key"]:
        print("ELEVENLABS_API_KEY is not set in .env")
        return 1
    dict_id, dict_ver = (env.get("ELEVENLABS_PRONUNCIATION_ID") or "").strip(), (env.get("ELEVENLABS_PRONUNCIATION_VERSION") or "").strip()
    dictionary = {"pronunciation_dictionary_id": dict_id, "version_id": dict_ver} if dict_id and dict_ver else None
    existing = env.get("ELEVENLABS_AGENT_ID", "").strip()
    if existing:
        r = httpx.patch(f"{API}/{existing}", headers=headers, json=body(a.voice_id, dictionary), timeout=30)
        print("updated agent" if r.status_code == 200 else f"update failed: {r.status_code} {r.text[:400]}")
        return 0 if r.status_code == 200 else 1
    r = httpx.post(f"{API}/create", headers=headers, json=body(a.voice_id, dictionary), timeout=30)
    if r.status_code != 200:
        print(f"create failed: {r.status_code} {r.text[:600]}")
        return 1
    agent_id = r.json()["agent_id"]
    text = ENV.read_text()
    ENV.write_text(text + ("" if text.endswith("\n") else "\n") + f"ELEVENLABS_AGENT_ID={agent_id}\n")
    print(f"created agent {agent_id}; ELEVENLABS_AGENT_ID written to .env")
    return 0


if __name__ == "__main__":
    sys.exit(main())

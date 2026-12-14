"""Create Oni's ElevenLabs pronunciation dictionary (Mohit = moh-hith, /moʊ.hɪθ/) and record its id in .env.

    .venv/bin/python scripts/create_pronunciation_dictionary.py

Idempotent: if ELEVENLABS_PRONUNCIATION_ID is already set it does nothing (to change the rules, remove those two .env lines and
rerun; the old dictionary stays on the account, unused). Run scripts/create_voice_agent.py afterwards to attach it to the voice
agent. Prints no secrets; a dictionary id is not one.
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

from oni.pronunciation import IPA, RULES

ENV = Path(__file__).resolve().parents[1] / ".env"
URL = "https://api.elevenlabs.io/v1/pronunciation-dictionaries/add-from-rules"


def main() -> int:
    env = dotenv_values(ENV)
    key = env.get("ELEVENLABS_API_KEY", "")
    if not key:
        print("ELEVENLABS_API_KEY is not set in .env")
        return 1
    if (env.get("ELEVENLABS_PRONUNCIATION_ID") or "").strip():
        print("dictionary already recorded in .env; nothing to do")
        return 0
    r = httpx.post(URL, headers={"xi-api-key": key}, timeout=30,
                   json={"name": "Oni: how to say Mohit", "description": f"Mohit = /{IPA}/", "rules": RULES})
    if r.status_code != 200:
        print(f"create failed: {r.status_code} {r.text[:400]}")
        return 1
    d = r.json()
    text = ENV.read_text()
    ENV.write_text(text + ("" if text.endswith("\n") else "\n")
                   + f"ELEVENLABS_PRONUNCIATION_ID={d['id']}\nELEVENLABS_PRONUNCIATION_VERSION={d['version_id']}\n")
    print(f"created dictionary {d['id']} (version {d['version_id']}); recorded in .env")
    return 0


if __name__ == "__main__":
    sys.exit(main())

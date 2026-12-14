"""How Oni says Mohit's name out loud: moh-hith, /moʊ.hɪθ/ (short "i" as in "hit", never "heat").

ElevenLabs applies this through a pronunciation dictionary (created once by ``scripts/create_pronunciation_dictionary.py``,
its id kept in .env). Only some models honour phoneme rules: ``eleven_flash_v2`` (the realtime agent's model) does,
``eleven_flash_v2_5`` (the voiceover tool's default) does not, so a voiceover that names Mohit is switched to the former.
"""

from __future__ import annotations

import os
import re
from typing import Any

IPA = "moʊ.hɪθ"
RULES: list[dict[str, str]] = [
    {"string_to_replace": word, "type": "phoneme", "alphabet": "ipa", "phoneme": IPA} for word in ("Mohit", "mohit", "MOHIT")
]
PHONEME_MODEL = "eleven_flash_v2"  # a model that applies phoneme rules from a dictionary (English only)
_NAME = re.compile(r"\bmohit", re.IGNORECASE)


def locators() -> list[dict[str, str]]:
    """The dictionary to attach to a text-to-speech request or the voice agent; empty until the script has run."""
    dict_id = os.environ.get("ELEVENLABS_PRONUNCIATION_ID", "").strip()
    if not dict_id:
        return []
    version = os.environ.get("ELEVENLABS_PRONUNCIATION_VERSION", "").strip()
    return [{"pronunciation_dictionary_id": dict_id, **({"version_id": version} if version else {})}]


def apply(text: str, body: dict[str, Any]) -> dict[str, Any]:
    """Return a text-to-speech request body that pronounces Mohit correctly, if ``text`` names him and a dictionary exists."""
    found = locators()
    if not found or not _NAME.search(text):
        return body
    return {**body, "model_id": PHONEME_MODEL, "pronunciation_dictionary_locators": found}

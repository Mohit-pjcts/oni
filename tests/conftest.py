"""Test isolation: every test gets a private ONI_DATA_DIR and never sees real state."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("ONI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ONI_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("ONI_MEDIA_DIR", str(tmp_path / "media"))
    # Never read the real .env in tests: it holds paths and keys for live services, and a test must
    # not be able to reach Gmail, ElevenLabs or RunPod by accident (this happened once).
    monkeypatch.setattr("oni.config.load_dotenv", lambda *a, **k: False)
    for var in ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "RUNPOD_API_KEY", "GMAIL_MCP_SERVER_PATH",
                "GOOGLE_CALENDAR_MCP_SERVER_PATH", "GOOGLE_CALENDAR_MCP_CREDENTIALS", "ONI_NOTIFY_HANDLE"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path

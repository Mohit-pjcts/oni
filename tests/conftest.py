"""Test isolation: every test gets a private ONI_DATA_DIR and never sees real state."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("ONI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ONI_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("ONI_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)
    return tmp_path

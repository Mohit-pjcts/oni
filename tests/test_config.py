"""Settings from ``.env``, as somebody has them who copied ``.env.example`` and filled in nothing."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from oni import config
from oni.config import load_dotenv

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An ``.env`` of our own and an environment that is put back afterwards, whatever ``load_dotenv`` adds to it."""
    env = tmp_path / ".env"
    monkeypatch.setattr(config, "dotenv_file", lambda: env)
    monkeypatch.setattr(config, "load_dotenv", load_dotenv)  # conftest puts a stand-in there for every test
    monkeypatch.setattr(os, "environ", os.environ.copy())
    return env


def test_a_copied_example_means_the_defaults(env_file: Path) -> None:
    for name in ("ONI_DATA_DIR", "ONI_VAULT_DIR", "ONI_MEDIA_DIR", "ONI_DASHBOARD_DIR", "ONI_SERVER_PORT", "CODEX_HOME"):
        os.environ.pop(name, None)
    unset = config.get_settings()
    env_file.write_text((REPO / ".env.example").read_text())
    assert config.get_settings() == unset
    assert unset.dashboard_dir == REPO / "dashboard" / "dist"  # and not the folder Oni was started in
    assert "CODEX_HOME" not in os.environ and "ANTHROPIC_API_KEY" not in os.environ


def test_the_environment_wins_over_the_file(env_file: Path) -> None:
    os.environ["ONI_SERVER_PORT"], os.environ["ELEVENLABS_API_KEY"] = "8123", ""
    env_file.write_text("ONI_SERVER_PORT=9999\nELEVENLABS_API_KEY=from-the-file\nONI_NOTIFY_HANDLE=me@example.com  # a comment\n")
    settings = config.get_settings()
    assert settings.server_port == 8123 and settings.notify_handle == "me@example.com"
    assert os.environ["ELEVENLABS_API_KEY"] == ""  # set to nothing on purpose, as the demo and the eval do

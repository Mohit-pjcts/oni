"""Paths, environment and the subscription-billing guard.

Everything that reads configuration goes through here so tests can redirect state to a
temp dir by setting ``ONI_DATA_DIR`` (see ``tests/conftest.py``).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

# Env vars that, if present in the Claude child process, force Console (pay-per-token)
# billing instead of the claude.ai subscription. They are stripped from the engine env.
BILLING_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

# What a key or a password is usually called in an environment.
SECRET_NAME = re.compile(r"(?:^|_)(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS)$", re.IGNORECASE)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def _expand(value: str) -> Path:
    return Path(os.path.expanduser(value)).resolve()


@dataclass(frozen=True)
class Settings:
    """Resolved runtime settings. Build with :func:`get_settings`."""

    data_dir: Path
    vault_dir: Path
    media_dir: Path
    tools_host: str
    tools_port: int
    server_host: str
    server_port: int
    dashboard_dir: Path
    notify_handle: str
    runpod_monthly_cap_usd: float
    job_retention_days: float = 0.0  # 0 = keep background-job Threads forever (oni.retention)

    @property
    def tools_url(self) -> str:
        return f"http://{self.tools_host}:{self.tools_port}/mcp"

    def db_path(self, name: str) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / name


def _days(name: str) -> float:
    """A number of days, or 0 (off) for anything else: a typo must never start deleting things."""
    try:
        days = float(os.environ.get(name, "").strip() or 0)
    except ValueError:
        return 0.0
    return days if 1 <= days < float("inf") else 0.0


def dotenv_file() -> Path:
    """The ``.env`` that :func:`get_settings` loads: the nearest one above this file."""
    folders = Path(__file__).resolve().parents
    return next((f / ".env" for f in folders if (f / ".env").is_file()), folders[2] / ".env")


def load_dotenv() -> None:
    """Put ``.env`` into the environment. What is set there already wins. A blank line sets nothing: ``.env.example`` lists
    every variable and leaves most of them blank for "use the default", and an empty path would mean the current folder."""
    for name, value in dotenv_values(dotenv_file()).items():
        if value:
            os.environ.setdefault(name, value)


def get_settings() -> Settings:
    """Read settings from the environment (loading ``.env`` once, idempotent)."""
    load_dotenv()
    return Settings(
        data_dir=_expand(os.environ.get("ONI_DATA_DIR", "~/.oni")),
        vault_dir=_expand(os.environ.get("ONI_VAULT_DIR", "~/Documents/OniVault")),
        media_dir=_expand(os.environ.get("ONI_MEDIA_DIR", "~/Documents/OniMedia")),
        tools_host="127.0.0.1",
        tools_port=int(os.environ.get("ONI_TOOLS_PORT", "8770")),
        server_host=os.environ.get("ONI_SERVER_HOST", "127.0.0.1"),
        server_port=int(os.environ.get("ONI_SERVER_PORT", "8765")),
        dashboard_dir=_expand(os.environ.get("ONI_DASHBOARD_DIR", str(Path(__file__).resolve().parents[2] / "dashboard" / "dist"))),
        notify_handle=os.environ.get("ONI_NOTIFY_HANDLE", "").strip(),
        runpod_monthly_cap_usd=float(os.environ.get("RUNPOD_MONTHLY_CAP_USD", "20")),
        job_retention_days=_days("ONI_JOB_RETENTION_DAYS"),
    )


# For a Claude process that nobody sits in front of. With telemetry on, a new process fetches its remote feature switches
# before its first request and waits about a second for them; without it, it uses the ones it was built with.
# The CLI also asks a model for a title of every new session, which nobody sees here.
QUICK_START = {"DISABLE_TELEMETRY": "1", "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1"}


def engine_env() -> dict[str, str]:
    """Environment for the Claude child process, with billing-forcing keys removed and none of Oni's own secrets.

    The SDK merges ``options.env`` over ``os.environ``; setting a key to ``""`` is the
    only way to blank an inherited variable, so that is what we do. Verified by the
    spike: ``apiKeySource`` reports ``none`` on the subscription. The other keys go because every shell command
    inherits this environment; Claude's own (its login token, say) stay.
    """
    secrets = (name for name in os.environ if SECRET_NAME.search(name) and not name.startswith("CLAUDE"))
    return dict.fromkeys((*BILLING_KEYS, *secrets), "")

"""Which of Oni's own limits are on. Mohit switches them in the Cost tab.

These are the lines Oni draws for itself, below what a provider allows. Switching one off never gets past the provider: Claude's
and Codex's real limits still end a turn, and ElevenLabs credits are still never used beyond the plan. RunPod is the one that
costs money: without its cap, only the account's balance stops the spending.

A small file like the model choice (:mod:`oni.choice`), read each time it matters, because the server and oni-tools are two
processes. Anything but a clear "off" counts as on, so a missing or damaged file can only make Oni more careful.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

FILE = "caps.json"
CAPS = (
    "claude_five_hour",  # background work waits above 70% of Claude's 5-hour window
    "claude_week",  # and above 90% of the week
    "codex",  # background work leaves the last fifth of Codex's 5 hours and the last tenth of its week
    "elevenlabs",  # credits kept back for spoken replies
    "runpod",  # the monthly spending cap
)


def load(data_dir: Path) -> dict[str, bool]:
    try:
        saved = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        saved = {}
    except (OSError, ValueError):
        log.warning("%s cannot be read: every cap is on", FILE)
        saved = {}
    return {name: not (isinstance(saved, dict) and saved.get(name) is False) for name in CAPS}


def on(data_dir: Path, name: str) -> bool:
    return load(data_dir)[name]


def switch(data_dir: Path, changes: dict[str, bool]) -> dict[str, bool]:
    """Switch some, leave the rest. The file is replaced in one step, so a reader sees the old set or the new one."""
    if unknown := changes.keys() - set(CAPS):
        raise ValueError(f"no such cap: {', '.join(sorted(unknown))}")
    now = load(data_dir) | changes
    data_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=data_dir, prefix=FILE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(now, f)
        os.replace(tmp, data_dir / FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    log.info("caps: %s", ", ".join(f"{name} {'on' if is_on else 'off'}" for name, is_on in changes.items()))
    return now

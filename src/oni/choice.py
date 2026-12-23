"""Which Claude model answers Mohit, and how much effort it puts in.

One choice for the chat, Talk, the phone and the ``oni`` terminal. It is a small file rather than a setting in ``.env``, so
that the page can change it while Oni runs: every turn reads it, and the next message already uses it. Background work does
not follow it (that stays on Haiku), and Codex has its own model and effort.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, get_args

log = logging.getLogger(__name__)

Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORTS: tuple[Effort, ...] = get_args(Effort)
# Full names, because what an alias like "sonnet" means depends on the version of the Claude CLI that reads it.
MODELS = {"claude-sonnet-5-6": "Sonnet 5.6", "claude-opus-5-6": "Opus 5.6", "claude-haiku-5-5": "Haiku 5.5"}
ALIASES = {"sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6", "haiku": "claude-haiku-5-5"}
DEFAULT_MODEL = "claude-sonnet-5-6"
DEFAULT_EFFORT: Effort = "medium"
FILE = "model.json"


@dataclass(frozen=True)
class Choice:
    model: str
    effort: Effort


def full_name(model: str) -> str:
    """``sonnet`` -> ``claude-sonnet-5-6``. Any other name is passed on as it is."""
    return ALIASES.get(model.strip().lower(), model.strip())


def _effort(value: object) -> Effort | None:
    return next((e for e in EFFORTS if e == str(value or "").strip().lower()), None)


def default() -> Choice:
    """What applies until Mohit picks something: ``ONI_MODEL`` and ``ONI_EFFORT``, or Oni's own defaults."""
    return Choice(full_name(os.environ.get("ONI_MODEL") or DEFAULT_MODEL), _effort(os.environ.get("ONI_EFFORT")) or DEFAULT_EFFORT)


def load(data_dir: Path) -> Choice:
    """The saved choice. A missing or broken file, or a model that is no longer offered, means the default."""
    fallback = default()
    try:
        saved = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
        model, effort = saved.get("model"), _effort(saved.get("effort"))
    except FileNotFoundError:
        return fallback
    except (OSError, ValueError, AttributeError):
        log.warning("%s cannot be read: using %s", FILE, fallback.model)
        return fallback
    return Choice(model if model in MODELS else fallback.model, effort or fallback.effort)


def save(data_dir: Path, choice: Choice) -> None:
    """Replace the file in one step, so that a turn starting now reads either the old choice or the new one."""
    data_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=data_dir, prefix=FILE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(choice), f)
        os.replace(tmp, data_dir / FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise

"""The Media Library: ``~/Documents/OniMedia/`` (PLAN decision 15).

Every generated file (Codex images, ElevenLabs audio, RunPod output, trained models) is stored
as ``<kind>/<YYYY-MM>/<stamp>-<slug>.<ext>`` with a ``.json`` sidecar recording the prompt,
engine, cost and thread. The Library is separate from the Vault, which holds Notes.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

KINDS = ("image", "audio", "video", "model", "text", "other")

# Set by oni-tools for the duration of one tool call when the calling session belongs to a Space:
# (space id, that Space's ``<files>/Oni/media`` folder). Generated media then lands beside the Space's
# files instead of the global Library, and its sidecar records the Space.
SPACE_MEDIA: ContextVar[tuple[str, Path] | None] = ContextVar("space_media", default=None)


def current_space() -> str | None:
    """The Space of the turn calling an oni-tools tool (set from the ``X-Oni-Space`` header), or None."""
    found = SPACE_MEDIA.get()
    return found[0] if found else None


@dataclass(frozen=True)
class MediaItem:
    path: Path
    kind: str
    meta: dict[str, Any]


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return (s[:limit].strip("-")) or "untitled"


class MediaLibrary:
    def __init__(self, root: Path, extra_roots: Callable[[], list[tuple[str, Path]]] | None = None) -> None:
        self.root = root
        self._extra_roots = extra_roots  # every Space's media folder, for listing (the Media tab reads all)

    def _dest(self, kind: str, label: str, ext: str) -> Path:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        now = datetime.now()
        space = SPACE_MEDIA.get()
        folder = (space[1] if space else self.root) / kind / now.strftime("%Y-%m")
        folder.mkdir(parents=True, exist_ok=True)
        ext = ext.lstrip(".").lower() or "bin"
        dest = folder / f"{now.strftime('%Y%m%d-%H%M%S')}-{_slug(label)}.{ext}"
        n = 1
        while dest.exists():  # two generations in the same second must not overwrite
            dest = dest.with_name(f"{dest.stem.rsplit('~', 1)[0]}~{n}{dest.suffix}")
            n += 1
        return dest

    def _sidecar(self, dest: Path, kind: str, meta: dict[str, Any]) -> MediaItem:
        space = SPACE_MEDIA.get()
        full = {"kind": kind, "file": dest.name, "created_at": time.time(),
                **({"space": space[0]} if space else {}), **meta}
        dest.with_name(dest.name + ".json").write_text(json.dumps(full, indent=2, default=str))
        return MediaItem(dest, kind, full)

    def save_bytes(self, kind: str, label: str, ext: str, data: bytes, **meta: Any) -> MediaItem:
        dest = self._dest(kind, label, ext)
        dest.write_bytes(data)
        return self._sidecar(dest, kind, meta)

    def adopt(self, kind: str, label: str, src: Path, **meta: Any) -> MediaItem:
        """Copy an existing file (e.g. one Codex wrote) into the Library with a sidecar."""
        src = Path(src)
        if not src.is_file():
            raise FileNotFoundError(src)
        dest = self._dest(kind, label, src.suffix)
        shutil.copy2(src, dest)
        return self._sidecar(dest, kind, {"source_file": str(src), **meta})

    def roots(self) -> list[tuple[str | None, Path]]:
        out: list[tuple[str | None, Path]] = [(None, self.root)]
        if self._extra_roots:
            out += [(sid, path) for sid, path in self._extra_roots() if path.exists()]
        return out

    def find(self, path: str) -> Path | None:
        """The media file at ``path`` if this library made it: inside one of its folders, with its sidecar beside it.

        Links are followed before the check, so nothing in a library folder can point the dashboard at another file."""
        try:
            real = Path(path).resolve(strict=True)
        except (OSError, ValueError):
            return None
        inside = any(real.is_relative_to(root.resolve()) for _, root in self.roots())
        return real if inside and real.is_file() and real.with_name(real.name + ".json").is_file() else None

    def list(self, kind: str | None = None, limit: int = 50, space: str | None = None) -> list[MediaItem]:
        items: list[MediaItem] = []
        sidecars: list[Path] = []
        for sid, root in self.roots():
            if space is not None and (sid or "none") != space:  # space=None lists every root
                continue
            if root.exists():
                sidecars += list(root.rglob("*.json"))
        for sidecar in sorted(sidecars, key=lambda p: p.stat().st_mtime, reverse=True):
            media = sidecar.with_name(sidecar.name[: -len(".json")])
            if not media.is_file():
                continue
            try:
                meta = json.loads(sidecar.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if kind and meta.get("kind") != kind:
                continue
            items.append(MediaItem(media, meta.get("kind", "other"), meta))
            if len(items) >= limit:
                break
        return items

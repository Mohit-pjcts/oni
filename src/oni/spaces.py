"""Spaces: the topics Oni files a conversation under (docs/plans/spaces.md).

A Space is defined by its **home note** in the Vault: any note whose frontmatter carries
``space:``. Mohit can edit the note in Obsidian and Oni picks the change up on the next read
(the registry re-scans when a note's mtime changes), so the Vault stays the single source.

Frontmatter (prefixed so it never collides with Obsidian's own ``aliases``)::

    space: "MATH9100"
    space_aliases: ["Math 9100", "calculus"]
    space_description: "Course MATH9100 ..."
    space_files: "~/Documents/Courses/MATH9100"
    space_status: active            # or archived

Oni's own output for a Space goes to ``<space_files>/Oni/`` (media in ``Oni/media/``); the
rest of ``space_files`` is Mohit's material, which Oni reads but does not reorganise.
``NO_SPACE`` is the bucket for messages that fit no Space; its files go to ``~/.oni/scratch``.
"""

from __future__ import annotations

import builtins  # inside a class with a list() method, a bare `list[...]` means that method
import fnmatch
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import yaml

from oni.vault import layout

log = logging.getLogger(__name__)

NO_SPACE = "none"
OUTPUT_DIR = "Oni"
SKIP_DIRS = {".git", ".obsidian", "_trash", "_conflicts", ".trash"}
TRUSTED_NOTE = "Oni — Trusted Sources.md"
DEFAULT_FILES_ROOT = Path("~/Documents/Oni Spaces")


@dataclass(frozen=True)
class Space:
    """One Space, as read from its home note."""

    id: str
    aliases: tuple[str, ...]
    description: str
    files: Path
    status: str
    note: str  # Vault-relative path of the home note

    @property
    def active(self) -> bool:
        return self.status != "archived"

    @property
    def output_dir(self) -> Path:
        return self.files / OUTPUT_DIR

    @property
    def media_dir(self) -> Path:
        return self.output_dir / "media"

    @property
    def folder(self) -> str:
        """The Vault folder the home note lives in (where its Working Log goes)."""
        return str(Path(self.note).parent) if "/" in self.note else ""

    @property
    def working_log(self) -> str:
        name = f"{self.id} — Working Log.md"
        return f"{self.folder}/{name}" if self.folder else name

    def to_dict(self) -> dict:
        return {
            "id": self.id, "aliases": list(self.aliases), "description": self.description,
            "files": str(self.files), "output_dir": str(self.output_dir), "status": self.status,
            "note": self.note, "working_log": self.working_log,
        }


def split_frontmatter(text: str) -> tuple[dict, str, str]:
    """``(fields, raw_front, body)``; ``({}, "", text)`` when the note has no frontmatter."""
    if not text.startswith("---\n"):
        return {}, "", text
    end = text.find("\n---", 4)
    if end < 0:
        return {}, "", text
    raw = text[4:end]
    try:
        fields = yaml.safe_load(raw) or {}
    except yaml.YAMLError:
        return {}, raw, text[end + 4:].lstrip("\n")
    return (fields if isinstance(fields, dict) else {}), raw, text[end + 4:].lstrip("\n")


def _as_tuple(value) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value if str(v).strip())


def _space_from(rel: str, fields: dict) -> Space | None:
    sid = str(fields.get("space") or "").strip()
    if not sid or sid == NO_SPACE:
        return None
    files = Path(str(fields.get("space_files") or (DEFAULT_FILES_ROOT / sid))).expanduser()
    return Space(
        id=sid,
        aliases=_as_tuple(fields.get("space_aliases")),
        description=str(fields.get("space_description") or "").strip(),
        files=files,
        status=str(fields.get("space_status") or "active").strip().lower(),
        note=rel,
    )


class SpaceRegistry:
    """Spaces read from Vault home notes, re-scanned only when a note changes."""

    def __init__(self, vault_dir: Path) -> None:
        self.vault_dir = Path(vault_dir)
        self._lock = threading.Lock()
        self._mtimes: dict[str, float] = {}
        self._fields: dict[str, dict] = {}

    def _notes(self):
        for path in self.vault_dir.rglob("*.md"):
            rel = path.relative_to(self.vault_dir)
            if rel.parts and rel.parts[0] in SKIP_DIRS:
                continue
            yield path, rel.as_posix()

    def _refresh(self) -> None:
        seen: set[str] = set()
        for path, rel in self._notes():
            seen.add(rel)
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if self._mtimes.get(rel) == mtime:
                continue
            self._mtimes[rel] = mtime
            try:
                head = path.read_text(encoding="utf-8", errors="replace")[:4000]
            except OSError:
                continue
            fields, _, _ = split_frontmatter(head) if "space:" in head[:4000] else ({}, "", "")
            if fields.get("space"):
                self._fields[rel] = fields
            else:
                self._fields.pop(rel, None)
        for gone in set(self._mtimes) - seen:
            self._mtimes.pop(gone, None)
            self._fields.pop(gone, None)

    def list(self, include_archived: bool = True) -> list[Space]:
        with self._lock:
            self._refresh()
            spaces = [s for rel, f in self._fields.items() if (s := _space_from(rel, f))]
        by_id: dict[str, Space] = {}
        for s in sorted(spaces, key=lambda s: s.note):  # first note wins on a duplicate id
            by_id.setdefault(s.id.lower(), s)
        out = sorted(by_id.values(), key=lambda s: s.id.lower())
        return out if include_archived else [s for s in out if s.active]

    def get(self, space_id: str | None) -> Space | None:
        if not space_id or space_id == NO_SPACE:
            return None
        key = space_id.strip().lower()
        return next((s for s in self.list() if s.id.lower() == key), None)

    # ---- writes (plain code, never a model) ---------------------------------------------

    def set_status(self, space_id: str, status: str) -> Space:
        """Archive or reopen a Space by rewriting ``space_status`` in its home note."""
        if status not in ("active", "archived"):
            raise ValueError("status must be active or archived")
        space = self.get(space_id)
        if space is None:
            raise KeyError(space_id)
        path = self.vault_dir / space.note
        text = path.read_text(encoding="utf-8")
        if re.search(r"(?m)^space_status:.*$", text):
            text = re.sub(r"(?m)^space_status:.*$", f"space_status: {status}", text, count=1)
        else:
            text = text.replace(f"space: {json.dumps(space.id)}", f"space: {json.dumps(space.id)}\nspace_status: {status}", 1)
        path.write_text(text, encoding="utf-8")
        return self.get(space_id)  # type: ignore[return-value]

    def create(self, name: str, description: str, aliases: builtins.list[str] | None = None,
               files: str | None = None, folder: str = "Spaces") -> Space:
        """Create a new Space's home note (only after Mohit said yes to "make a space?")."""
        name = re.sub(r"[\\/:*?\"<>|#^\[\]]", "", name).strip()
        if not name or name == NO_SPACE:
            raise ValueError("a Space needs a name")
        if self.get(name):
            raise ValueError(f"Space {name} already exists")
        files_dir = files or str(DEFAULT_FILES_ROOT / name)
        front = "\n".join([
            "---", "oni: true", f"created: {date.today().isoformat()}", "type: space", "para: area",
            f"space: {json.dumps(name)}",
            f"space_aliases: {json.dumps(list(aliases or []), ensure_ascii=False)}",
            f"space_description: {json.dumps(description.strip(), ensure_ascii=False)}",
            f"space_files: {json.dumps(files_dir, ensure_ascii=False)}",
            "space_status: active", "---", "",
        ])
        body = f"# {name}\n\n{description.strip()}\n"
        if layout.organized(self.vault_dir):
            front = front.replace("type: space", f"type: space\nupdated: {date.today().isoformat()}")
        base = layout.folder(self.vault_dir, "Subjects") if folder == "Spaces" else self.vault_dir
        path = base / folder / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(front + body, encoding="utf-8")
        return self.get(name)  # type: ignore[return-value]


# ---- trusted sources -----------------------------------------------------------------------

@dataclass
class TrustedSources:
    """Sites and senders whose content does not taint a session (``Oni — Trusted Sources.md``)."""

    sites: list[str] = field(default_factory=list)
    email_senders: list[str] = field(default_factory=list)
    contacts_trusted: bool = False

    @classmethod
    def parse(cls, text: str) -> TrustedSources:
        out, section = cls(), ""
        for line in text.splitlines():
            if line.startswith("## "):
                section = line[3:].strip().lower()
                continue
            item = line.strip()
            if not item.startswith("- "):
                continue
            value = item[2:].strip().strip("`").lower()
            if section.startswith("site"):
                out.sites.append(value)
            elif section.startswith("email"):
                out.email_senders.append(value)
            elif section.startswith("message") and "contacts" in value:
                out.contacts_trusted = True
        return out

    def site_trusted(self, url: str) -> bool:
        host = (urlparse(url if "://" in url else f"https://{url}").hostname or "").lower()
        if not host:
            return False
        for pattern in self.sites:
            pattern = pattern.split("/")[0]
            if host == pattern or fnmatch.fnmatch(host, pattern) or (
                pattern.startswith("*.") and host == pattern[2:]
            ):
                return True
        return False

    def sender_trusted(self, address: str) -> bool:
        address = address.strip().lower()
        m = re.search(r"<([^>]+)>", address)
        if m:
            address = m.group(1)
        return any(fnmatch.fnmatch(address, p) for p in self.email_senders)


def load_trusted(vault_dir: Path) -> TrustedSources:
    path = Path(vault_dir) / TRUSTED_NOTE
    try:
        return TrustedSources.parse(path.read_text(encoding="utf-8"))
    except OSError:
        return TrustedSources()


def add_trusted(vault_dir: Path, kind: str, value: str) -> None:
    """Append a site or sender to the Trusted Sources note (Mohit's "Always trust" click only)."""
    value = value.strip().lower()
    if not value or any(c in value for c in "\n\r"):
        raise ValueError("bad value")
    heading = {"site": "## Sites", "sender": "## Email senders"}[kind]
    path = Path(vault_dir) / TRUSTED_NOTE
    text = path.read_text(encoding="utf-8") if path.exists() else f"# Oni — Trusted Sources\n\n{heading}\n"
    if heading not in text:
        text = text.rstrip("\n") + f"\n\n{heading}\n"
    lines = text.splitlines()
    i = lines.index(heading) + 1
    while i < len(lines) and lines[i].startswith("- "):
        if lines[i][2:].strip().lower() == value:
            return
        i += 1
    lines.insert(i, f"- {value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

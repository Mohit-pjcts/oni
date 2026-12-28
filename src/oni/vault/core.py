"""The Vault: Oni's Obsidian note store (ported from v1's ``obsidian_tools.py``).

Behaviour preserved from v1 / ADRs 0001-0003:
- writes and deletes are autonomous (no confirmation, no per-turn cap);
- ``update`` / ``delete`` / ``writeback`` only touch Notes carrying ``oni: true`` in their
  frontmatter, so a Note Mohit wrote himself is never silently overwritten;
- delete moves to ``_trash/``; ``_conflicts/`` and ``_trash/`` are never searched or edited;
- new Notes get related-note links added automatically.

New in v2 (merged Vault plan, stages B-D):
- every search hit carries the note's relative path and heading, so answers can cite files;
- results are ranked hybrid-first (exact phrase + BM25 + dense), not exact-substring-first;
- ``writeback`` records a dated, sourced fact in the right note (or Inbox) and appends one
  line to the Write-back Log, following the vault README's conventions.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from oni.vault.embed import Embedder
from oni.vault.index import (
    FULL_READ_CHARS,
    VaultIndex,
    card,
    in_reserved_dir,
    outline,
    read_section,
    strip_frontmatter,
)
from oni.vault.layout import HOMES, folder, organized
from oni.vault.rerank import Reranker

TRASH_DIR_NAME = "_trash"
INBOX_TITLE = "Inbox"
LOG_TITLE = "Write-back Log"
TRUSTED_TITLE = "Oni — Trusted Sources"
HKT = ZoneInfo("Asia/Hong_Kong")

MAX_RESULTS = 10
MAX_READ_BYTES = 200_000
MAX_RELATED = 5
SNIPPET_RADIUS = 80

_TITLE_STOPWORDS = {
    "with", "from", "into", "your", "about", "this", "that", "note", "notes",
    "overview", "and", "the", "for",
}


@dataclass(frozen=True)
class Hit:
    """One search result, citable by ``path``."""

    path: str  # relative to the vault root, e.g. "Projects/Oni.md"
    title: str
    heading: str
    snippet: str
    exact: bool  # the query appeared verbatim in the note
    confident: bool = True  # False: the reranker found nothing that clearly answers the query

    def line(self) -> str:
        where = f"{self.path} › {self.heading}" if self.heading else self.path
        tag = "" if self.exact else " (related passage)"
        return f"- {where}{tag}: …{self.snippet}…"


def _sanitize_title(title: str) -> str:
    cleaned = title.strip().replace("/", "-")
    if not cleaned:
        raise ValueError("title cannot be empty")
    return cleaned


def _frontmatter_field(content: str, name: str) -> str | None:
    if not content.startswith("---"):
        return None
    end = content.find("\n---", 3)
    if end == -1:
        return None
    m = re.search(rf"^{re.escape(name)}:\s*(.+?)\s*$", content[3:end], re.MULTILINE)
    return m.group(1).strip() if m else None


def is_oni_authored(content: str) -> bool:
    return (_frontmatter_field(content, "oni") or "").lower() == "true"


def _frontmatter_block(*, created: str, updated: str | None = None, kind: str = "", summary: str = "",
                       aliases: list[str] | None = None) -> str:
    lines = ["---", "oni: true", f"created: {created}"]
    if kind:
        lines.append(f"type: {kind}")
        updated = updated or created
    if updated:
        lines.append(f"updated: {updated}")
    if names := [" ".join(a.split()) for a in aliases or [] if a.strip()]:
        lines.append("aliases: " + json.dumps(names, ensure_ascii=False))  # JSON is valid YAML, whatever the text holds
    if summary.strip():
        lines.append("summary: " + json.dumps(" ".join(summary.split()), ensure_ascii=False))
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def _set_updated(content: str, day: str) -> str:
    """Set ``updated:`` in the frontmatter (add it if missing). No-op without frontmatter."""
    if not content.startswith("---"):
        return content
    end = content.find("\n---", 3)
    if end == -1:
        return content
    fm = content[3:end]
    if re.search(r"^updated:", fm, re.MULTILINE):
        fm = re.sub(r"^updated:.*$", f"updated: {day}", fm, flags=re.MULTILINE)
    else:
        fm = fm.rstrip("\n") + f"\nupdated: {day}"
    return "---" + fm + content[end:]


def set_card(content: str, summary: str, aliases: list[str] | None = None) -> str:
    """Set the ``summary`` (and ``aliases``, if given) in the front matter; every other line and the text stay as they are."""
    if not content.startswith("---\n") or "\n---" not in content[3:]:
        raise ValueError("the note has no front matter")
    end = content.index("\n---", 3)
    head, rest = content[: end + 1], content[end + 1 :]
    fields: dict[str, object] = {"summary": " ".join(summary.split())}
    if aliases:
        fields["aliases"] = aliases
    for name, value in fields.items():
        head = re.sub(rf"^{name}:.*\n(?:[ \t]+.*\n|- .*\n)*", "", head, flags=re.MULTILINE)
        head += f"{name}: {json.dumps(value, ensure_ascii=False)}\n"
    return head + rest


def _atomic_write(path: Path, text: str) -> None:
    """Write via a temp file + rename so a concurrent reader (or a git sync) never sees half a note."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".oni-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def _insert_newest_first(content: str, line: str) -> str:
    """Insert a bullet above the first top-level bullet (the Inbox/Log are newest-at-top).
    Drops an ``- (empty ...)`` placeholder. Appends at the end if the note has no bullets."""
    body = strip_frontmatter(content)
    head = content[: len(content) - len(body)]  # its lists (tags, aliases) are bullets too, and not ours to add to
    lines = [ln for ln in body.split("\n") if not ln.startswith("- (empty")]
    for i, ln in enumerate(lines):
        if ln.startswith("- "):
            lines.insert(i, line)
            return head + "\n".join(lines)
    return head + "\n".join(lines).rstrip("\n") + "\n\n" + line + "\n"


def _append_under_updates(content: str, line: str) -> str:
    """Append a bullet under a ``## Updates`` section at the end of a note (created if missing)."""
    if re.search(r"^## Updates\s*$", content, re.MULTILINE):
        return content.rstrip("\n") + "\n" + line + "\n"
    return content.rstrip("\n") + "\n\n## Updates\n\n" + line + "\n"


def _mutates(fn):
    """Mark a Vault method that writes notes: the search index re-checks the disk right after it."""
    import functools

    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        finally:
            self.index.invalidate()

    return wrapper


class Vault:
    """A note vault rooted at a directory."""

    def __init__(self, root: Path, cache_path: Path | None = None, embedder: Embedder | None = None,
                 reranker: Reranker | None = None):
        self.root = root
        self.index = VaultIndex(root, cache_path=cache_path, embedder=embedder, reranker=reranker)

    # ------------------------------------------------------------------ lookup

    def iter_notes(self) -> list[Path]:
        if not self.root.exists():
            return []
        return sorted(p for p in self.root.rglob("*.md") if not in_reserved_dir(p, self.root))

    def resolve(self, note: str, *, loosely: bool = True) -> Path | None:
        """Find a Note by relative path (``Projects/Oni.md`` or ``Projects/Oni``) or by exact
        title (filename stem) anywhere in the tree. Never returns a path outside the vault or
        inside a reserved folder."""
        raw = note.strip()
        if not raw:
            return None
        for candidate in (raw, raw + ".md"):
            p = (self.root / candidate)
            try:
                p.resolve().relative_to(self.root.resolve())
            except ValueError:
                continue
            if p.is_file() and p.suffix == ".md" and not in_reserved_dir(p, self.root):
                return p
        target = _sanitize_title(raw.removesuffix(".md"))
        for p in self.root.rglob("*.md"):
            if p.stem == target and not in_reserved_dir(p, self.root):
                return p
        return self._resolve_loosely(raw) if loosely else None

    def _resolve_loosely(self, raw: str) -> Path | None:
        """A path from before the note moved, or another name of it. Only when exactly one note fits, and never the
        Trusted Sources note, whose protection goes by its own name."""
        title = Path(raw).name.removesuffix(".md").casefold()
        by_title, by_name = [], []
        for p in self.iter_notes():
            if p.stem == TRUSTED_TITLE:
                continue
            if p.stem.casefold() == title:
                by_title.append(p)
            elif "/" not in raw:
                try:
                    names = card(p.read_text())[0]
                except (OSError, UnicodeDecodeError):
                    continue
                if any(n.casefold() == title for n in names):
                    by_name.append(p)
        found = by_title or by_name
        return found[0] if len(found) == 1 else None

    def rel(self, path: Path) -> str:
        return str(path.relative_to(self.root))

    # ------------------------------------------------------------------ search

    def search(self, query: str, limit: int = MAX_RESULTS) -> list[Hit]:
        """Exact-phrase matches merged with hybrid chunk retrieval, hybrid-ranked first.

        A Note found by both the verbatim phrase and the hybrid ranker comes first, then
        hybrid-only notes (best passage), then remaining verbatim-only notes."""
        if not self.root.exists() or not query.strip():
            return []
        needle = query.lower()
        exact: dict[str, Hit] = {}
        snap = self.index.snapshot()
        for rel, body in snap.bodies.items():
            ids = snap.by_note.get(rel)
            title = snap.chunks[ids[0]].title if ids else Path(rel).stem
            title_hit = needle in title.lower()
            idx = body.lower().find(needle)
            if not title_hit and idx == -1:
                continue
            heading, snippet = "", ""
            if idx != -1:
                heads = [h for h in outline(body) if h[1] <= idx]
                heading = heads[-1][2] if heads else ""
                a, b = max(0, idx - SNIPPET_RADIUS), min(len(body), idx + len(query) + SNIPPET_RADIUS)
                snippet = " ".join(body[a:b].split())
            exact[rel] = Hit(rel, title, heading, snippet, True)

        hybrid, confident = self.index.search_scored(query, top_k=limit)
        out: list[Hit] = []
        seen: set[str] = set()
        for chunk, _score in hybrid:
            seen.add(chunk.relpath)
            if chunk.relpath in exact:
                out.append(exact[chunk.relpath])
            else:
                out.append(Hit(chunk.relpath, chunk.title, chunk.heading, chunk.snippet[:240], False, confident))
        out.extend(h for rel, h in exact.items() if rel not in seen)
        return out[:limit]

    def search_many(self, queries: list[str], limit: int = MAX_RESULTS) -> list[Hit]:
        """Several phrasings of one question, merged by reciprocal-rank fusion over notes.

        A note ranked well by more than one phrasing rises; the first phrasing is the user's own words and
        gets double weight. Each note keeps the best-ranked passage any phrasing found."""
        queries = [q for q in dict.fromkeys(q.strip() for q in queries) if q][:4]
        if len(queries) <= 1:
            return self.search(queries[0], limit) if queries else []
        score: dict[str, float] = {}
        hit_for: dict[str, Hit] = {}
        confident_for: dict[str, bool] = {}
        for qi, q in enumerate(queries):
            for rank, h in enumerate(self.search(q, limit), 1):
                score[h.path] = score.get(h.path, 0.0) + (2.0 if qi == 0 else 1.0) / (60 + rank)
                hit_for.setdefault(h.path, h)
                confident_for[h.path] = confident_for.get(h.path, False) or h.confident
        return [replace(hit_for[p], confident=confident_for[p]) for p in sorted(score, key=lambda p: -score[p])][:limit]

    def format_hits(self, query: str, hits: list[Hit]) -> str:
        if not hits:
            return f"No notes found matching '{query}'."
        if not any(h.confident for h in hits):
            return (f"LOW CONFIDENCE: nothing in the Vault clearly answers '{query}'. These are only the nearest notes; "
                    "do not rely on them unless one plainly matches. If none does, tell Mohit it is not in his notes "
                    "(or retry once with different words).\n" + "\n".join(h.line() for h in hits))
        return ("Cite these paths when you use them. A match is not an answer: if none of these notes states it, "
                "say it is not in his notes.\n") + "\n".join(h.line() for h in hits)

    # -------------------------------------------------------------------- read

    def read(self, note: str, query: str = "", section: str = "") -> str:
        path = self.resolve(note)
        if path is None:
            return f"Error: no note '{note}' found in the vault."
        try:
            data = path.read_bytes()
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return f"Error: '{note}' is not a text file"
        except OSError as exc:
            return f"Error: could not read '{note}': {exc}"
        relpath = self.rel(path)
        body = strip_frontmatter(text)
        if section:
            found = read_section(body, section)
            if found is None:
                heads = ", ".join(h for _, _, h in outline(body)) or "(no headings)"
                return f"Error: no heading matching '{section}' in '{relpath}'. Headings: {heads}"
            return f"[{relpath} › {section}, {len(found)} of {len(body)} characters]\n\n{found}"
        if query:
            try:
                passages = self.index.read_relevant(relpath, query)
            except Exception:  # noqa: BLE001 - fall through to a plain read
                passages = None
            if passages:
                return (f"[{relpath}: passages matching '{query}', not the whole note ({len(body)} characters). "
                        "Call again with section=... or without query for more.]\n\n" + passages)
        if len(text) <= FULL_READ_CHARS or is_oni_authored(text):
            if len(data) > MAX_READ_BYTES:
                return f"Error: '{relpath}' is too large to read ({len(data)} bytes, cap {MAX_READ_BYTES})"
            return f"[{relpath}]\n\n{text}"
        cut = text.rfind("\n\n", 0, FULL_READ_CHARS)
        cut = cut if cut > FULL_READ_CHARS // 2 else FULL_READ_CHARS
        toc = "\n".join(f"{'  ' * (lvl - 1)}- {head}" for lvl, _, head in outline(body)[:60]) or "(no headings)"
        return (f"[{relpath}]\n\n{text[:cut]}\n\n[CUT: showing {cut} of {len(text)} characters. This is a partial "
                f"view: do not base an update on it. Outline:\n{toc}\n"
                "Fetch more with section='<heading>' or query='<what you need>'.]")

    # ------------------------------------------------------------------ writes

    def _related(self, title: str) -> list[str]:
        words = {w for w in re.findall(r"[a-zA-Z]{4,}", title.lower()) if w not in _TITLE_STOPWORDS}
        if not words:
            return []
        scored = []
        for other in (p.stem for p in self.iter_notes()):
            if other == title:
                continue
            overlap = len(words & set(re.findall(r"[a-zA-Z]{4,}", other.lower())))
            if overlap:
                scored.append((overlap, other))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return [t for _, t in scored[:MAX_RELATED]]

    @_mutates
    def create(self, title: str, content: str, about: str = "", summary: str = "", aliases: list[str] | None = None) -> str:
        """``about`` (a key of ``HOMES``) picks the folder in an organized vault; the older layout ignores it."""
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            clean = _sanitize_title(title)
        except ValueError as exc:
            return f"Error: {exc}"
        if (same := self.resolve(clean)) is not None:
            also = "" if same.stem.casefold() == clean.casefold() else f" ('{clean}' is another name of it)"
            return f"Error: a note titled '{same.stem}' already exists{also}. Update it instead."
        related = self._related(clean)
        body = content.rstrip("\n") + "\n"
        if related:
            body += "\n## Related Notes\n\n" + "\n".join(f"- [[{t}]]" for t in related) + "\n"
        kind = about if about in HOMES else "subject"
        dest = folder(self.root, HOMES.get(kind, "Subjects")) / f"{clean}.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        meta = _frontmatter_block(created=date.today().isoformat(), kind=kind if organized(self.root) else "",
                                  summary=summary, aliases=aliases)
        _atomic_write(dest, meta + body)
        if related:
            return f"Created '{self.rel(dest)}', linked to {len(related)} related note(s): {', '.join(related)}."
        return f"Created '{self.rel(dest)}' (no related notes found to link)."

    @_mutates
    def update(self, note: str, content: str, summary: str = "") -> str:
        path = self.resolve(note)
        if path is None:
            return f"Error: no note '{note}' found. Create it instead."
        try:
            current = path.read_text()
        except (OSError, UnicodeDecodeError) as exc:
            return f"Error: could not read '{note}' before updating it: {exc}"
        if not is_oni_authored(current):
            return (f"Error: '{self.rel(path)}' was not created by Oni (no 'oni: true' marker). "
                    "Refusing to overwrite a note Mohit may have written himself.")
        created = _frontmatter_field(current, "created") or date.today().isoformat()
        full = _frontmatter_block(created=created, updated=date.today().isoformat()) + content.rstrip("\n") + "\n"
        if organized(self.root):
            head = current[:current.index("\n---", 3) + 4]
            if summary.strip():
                head = set_card(head, summary)
            full = _set_updated(head, date.today().isoformat()) + "\n\n" + content.rstrip("\n") + "\n"
        _atomic_write(path, full)
        return f"Updated '{self.rel(path)}' ({len(current)} -> {len(full)} bytes)."

    @_mutates
    def put_skill(self, path: Path, content: str, summary: str, tried: bool) -> str:
        """Write one of Oni's skills (:mod:`oni.skills`), new or again. Never over a Note Mohit wrote, nor beside another of that name."""
        same = self.resolve(path.stem, loosely=False)
        if same is not None and same != path:
            return f"Error: a note titled '{path.stem}' already exists in '{self.rel(same)}'. Choose another name."
        today = date.today().isoformat()
        created = today
        if path.exists():
            current = path.read_text()
            if not is_oni_authored(current):
                return f"Error: Mohit wrote '{self.rel(path)}' himself, so it stays as it is. Choose another name."
            created = _frontmatter_field(current, "created") or today
        meta = _frontmatter_block(created=created, updated=today, kind="skill", summary=summary)
        _atomic_write(path, meta.replace("\n---\n", f"\nstatus: {'works' if tried else 'untested'}\n---\n", 1) + content.rstrip("\n") + "\n")
        return f"Saved '{self.rel(path)}'."

    @_mutates
    def skill_tried(self, path: Path) -> None:
        text = path.read_text() if path.is_file() else ""
        if is_oni_authored(text):
            _atomic_write(path, text.replace("\nstatus: untested\n", "\nstatus: works\n", 1))

    @_mutates
    def replace_front_matter(self, path: Path, content: str) -> None:
        """Write a note back with other front matter. Refuses if its text would change or Oni may not edit it."""
        current = path.read_text()
        if not is_oni_authored(current) or strip_frontmatter(current) != strip_frontmatter(content):
            raise ValueError("only the front matter of an Oni note may change")
        _atomic_write(path, content)

    @_mutates
    def delete(self, note: str) -> str:
        path = self.resolve(note, loosely=False)  # by its own name only
        if path is None:
            return f"Error: no note '{note}' found."
        try:
            content = path.read_text()
        except (OSError, UnicodeDecodeError) as exc:
            return f"Error: could not read '{note}' before deleting it: {exc}"
        if not is_oni_authored(content):
            return (f"Error: '{self.rel(path)}' was not created by Oni (no 'oni: true' marker). "
                    "Refusing to delete a note Mohit may have written himself.")
        try:
            self.move_to_trash(path)
        except (OSError, ValueError) as exc:
            return f"Error: could not move '{note}' to the trash: {exc}"
        return f"Deleted '{self.rel(path)}' (moved to _trash/; Mohit can restore it)."

    @_mutates
    def move_to_trash(self, path: Path) -> Path:
        rel = path.relative_to(self.root)
        if in_reserved_dir(path, self.root):
            raise ValueError(f"'{rel}' is already in a reserved folder")
        dest = self.root / TRASH_DIR_NAME / rel
        if dest.exists():
            stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
            dest = dest.with_name(f"{dest.stem} (deleted {stamp}){dest.suffix}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        path.replace(dest)
        return dest

    # --------------------------------------------------------------- write-back

    def _ensure_oni_note(self, title: str, intro: str) -> Path:
        """The Inbox / Write-back Log: found if present, created (Oni-authored) if not."""
        path = self.resolve(title)
        if path is not None:
            return path
        new = folder(self.root, "System") / f"{title}.md"
        kind = "inbox" if title == INBOX_TITLE else "log"
        _atomic_write(new, _frontmatter_block(created=date.today().isoformat(), kind=kind if organized(self.root) else "") + f"# {title}\n\n{intro}\n")
        return new

    @_mutates
    def log_change(self, text: str, now: datetime | None = None) -> None:
        """One Write-back Log line for a change made by plain code (a re-file, a Space created)."""
        when = (now or datetime.now(HKT)).astimezone(HKT)
        log = self._ensure_oni_note(LOG_TITLE, "Append-only changelog. Newest at the top.")
        line = f"- **{when.strftime('%Y-%m-%d %H:%M')} HKT**: {' '.join(text.split())}"
        text = _insert_newest_first(log.read_text(), line)
        _atomic_write(log, _set_updated(text, when.date().isoformat()) if organized(self.root) else text)

    @_mutates
    def writeback(self, fact: str, source: str, note: str = INBOX_TITLE, now: datetime | None = None) -> str:
        """Record a durable fact, dated and sourced, then log it (vault README rule 4).

        ``note`` is the canonical Note to add to; if it is missing or not Oni-authored the fact
        goes to the Inbox instead (never into a Note Mohit wrote). Skips a fact the target already
        contains. Appends exactly one line to the Write-back Log."""
        fact = " ".join(fact.split())
        source = " ".join(source.split()) or "conversation"
        if not fact:
            return "Error: nothing to record."
        when = (now or datetime.now(HKT)).astimezone(HKT)
        day = when.date().isoformat()

        target = self.resolve(note) if note else None
        redirected = ""
        if target is not None:
            try:
                if not is_oni_authored(target.read_text()):
                    redirected = f" ('{self.rel(target)}' is not Oni-authored, so it went to the Inbox)"
                    target = None
            except (OSError, UnicodeDecodeError):
                target = None
        elif note and _norm(note) != _norm(INBOX_TITLE):
            redirected = f" (no note '{note}' found, so it went to the Inbox)"
        if target is None:
            target = self._ensure_oni_note(INBOX_TITLE, "Quick captures land here when the right note isn't obvious.")

        content = target.read_text()
        if _norm(fact) in _norm(content):
            return f"Already recorded in '{self.rel(target)}'; nothing written."
        entry = f"- {day}: {fact} [{source}]"
        is_inbox = target.stem == INBOX_TITLE
        new = _insert_newest_first(content, entry) if is_inbox else _append_under_updates(content, entry)
        _atomic_write(target, _set_updated(new, day))

        log = self._ensure_oni_note(LOG_TITLE, "Append-only changelog. Newest at the top.")
        short = fact if len(fact) <= 140 else fact[:137] + "..."
        line = f"- **{when.strftime('%Y-%m-%d %H:%M')} HKT**: added to [[{target.stem}]]: {short} Source: {source}."
        text = _insert_newest_first(log.read_text(), line)
        _atomic_write(log, _set_updated(text, when.date().isoformat()) if organized(self.root) else text)
        return f"Recorded in '{self.rel(target)}' and logged{redirected}."

"""Keeps an organized Vault organized, whoever writes to it (Oni, Instinct, Obsidian, another agent).

Plain code, no model. It moves a note that landed in the wrong place to its home and leaves its text alone. What needs a
judgement (two notes with one title, a name two notes claim, a dead link) is listed in ``System/Vault Health.md``, which is
rewritten only when the list changes. It never edits the text of a note, merges or deletes one, and does nothing in the older layout.

Try it: ``python -m oni.vault.keeper <vault>`` reports, ``--tidy`` also moves.
"""

from __future__ import annotations

import argparse
import re
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import date
from pathlib import Path

from oni.vault.index import RESERVED_DIR_NAMES, card, strip_frontmatter
from oni.vault.layout import HOMES, organized

ROOT_NOTES = {"README.md", "AGENTS.md", "CLAUDE.md", "Oni — Trusted Sources.md"}
FOLDERS = {"System", "People", "Projects", "Courses", "Life", "Subjects", "Journal", "Archive"}
# Folders of the older layout, which an agent with an old copy or an old habit may still write to.
OLD_FOLDERS = {
    "Preferences and Rules": "Life", "Personal": "Life", "Career": "Life", "Decisions": "Life", "Life Admin": "Life",
    "What Works": "Life", "Study": "Courses", "Diary": "Journal", "Daily Logs": "Journal", "Personal Archive": "Archive",
    "Spaces": "Subjects", "Calendar": "Subjects",
}
HEALTH = Path("System/Vault Health.md")
NOW_DAYS = 7  # "Now" is what every agent reads first: older than this it misleads
SETTLE_S = 120.0  # a note touched this recently may still be being written
_LINK = re.compile(r"\[\[([^\]|#^]+)")
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)  # x[["a"]] in R is not a link
_UPDATED = re.compile(r"^updated:.*\n", re.MULTILINE)
_TYPE = re.compile(r"^type:\s*['\"]?([\w-]+)", re.MULTILINE)


def _notes(root: Path) -> list[Path]:
    found = []
    for path in root.rglob("*.md"):
        parts = path.relative_to(root).parts
        if parts[0] not in RESERVED_DIR_NAMES and not any(p.startswith(".") for p in parts) and not path.is_symlink():
            found.append(path)
    return sorted(found)


def home(root: Path, rel: Path, text: str) -> Path | None:
    """Where a misplaced note belongs, or None if it is fine where it is (or nobody can tell)."""
    if len(rel.parts) == 1:
        if rel.name in ROOT_NOTES:
            return None
        kind = _TYPE.search(text[: len(text) - len(strip_frontmatter(text))])
        return Path(HOMES.get(kind[1] if kind else "", "Subjects"), rel.name)
    top = rel.parts[0]
    if top in FOLDERS:
        return None
    if top.startswith("Semester "):
        return (Path("Archive/Courses") if (root / "Archive/Courses" / top).is_dir() else Path("Courses")) / rel
    return OLD_FOLDERS[top] / rel if top in OLD_FOLDERS else None


def _git_is_busy(root: Path) -> bool:
    return any((root / ".git" / f).exists() for f in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "index.lock"))


def tidy(root: Path, now: float | None = None) -> list[tuple[str, str]]:
    """Move misplaced notes home. Never over another note, nor while Git is in the middle of a merge."""
    if not organized(root) or _git_is_busy(root):
        return []
    now = time.time() if now is None else now
    notes = _notes(root)
    titles: dict[str, int] = defaultdict(int)
    for path in notes:
        titles[path.stem.casefold()] += 1
    moved = []
    for path in notes:
        rel = path.relative_to(root)
        try:
            if now - path.stat().st_mtime < SETTLE_S or titles[path.stem.casefold()] > 1:
                continue
            target = home(root, rel, path.read_text())
            if target is None:
                continue
            dest = root / target
            if dest.exists() or not dest.parent.resolve().is_relative_to(root.resolve()):
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            path.rename(dest)
        except (OSError, UnicodeDecodeError):
            continue
        moved.append((str(rel), str(target)))
    return moved


def one_date(root: Path) -> int:
    """After Git kept both sides of a log its front matter can hold two ``updated`` lines: keep the newest."""
    fixed = 0
    for path in _notes(root):
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        body = strip_frontmatter(text)
        head = text[: len(text) - len(body)]
        lines = _UPDATED.findall(head)
        if len(lines) < 2:
            continue
        newest = max(lines, key=lambda line: re.sub(r"[^\d-]", "", line.split(":", 1)[1]))
        rest = _UPDATED.sub("", head)
        path.write_text(rest[: rest.rindex("---")] + newest + "---\n" + body)
        fixed += 1
    return fixed


def check(root: Path, today: date | None = None) -> dict[str, list[str]]:
    """What a person or an agent should look at, by kind."""
    titles: dict[str, list[str]] = defaultdict(list)
    names: dict[str, set[str]] = defaultdict(set)
    texts: dict[str, str] = {}
    redirects: set[str] = set()
    for path in _notes(root):
        rel = str(path.relative_to(root))
        if rel == str(HEALTH):
            continue
        try:
            texts[rel] = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        titles[path.stem.casefold()].append(rel)
        kind = _TYPE.search(texts[rel])
        if kind and kind[1] == "redirect":  # an old name that points to the note in use: meant to share it
            redirects.add(rel)
            continue
        for name in card(texts[rel])[0]:
            names[name.casefold()].add(rel)
    found: dict[str, list[str]] = defaultdict(list)
    known = set(titles) | set(names) | {HEALTH.stem.casefold()}
    for rel, text in texts.items():
        path = Path(rel)
        if home(root, path, text) is not None or (len(path.parts) > 1 and path.parts[0] not in FOLDERS):
            found["In the wrong folder"].append(rel)
        if not text.startswith("---\n") or not _TYPE.search(text[: len(text) - len(strip_frontmatter(text))]):
            found["No front matter or type"].append(rel)
        if path.parts[0] in HOMES.values() and path.parts[0] != "Courses" and rel not in redirects and not path.stem.endswith("Working Log") and not card(text)[1]:
            found["No summary line"].append(rel)
        if re.search(r"^(<{7} |>{7} )", text, re.MULTILINE):
            found["Unresolved merge"].append(rel)
        if path.parts[0] != "Archive":
            for link in sorted({m.strip().rstrip("\\") for m in _LINK.findall(_CODE.sub("", text))}):
                if Path(link).suffix in ("", ".md") or "." in Path(link).name:
                    title = Path(link).name.removesuffix(".md").casefold()
                    if title and title not in known and not (root / link).exists():
                        found["Link to a note that does not exist"].append(f"{rel} → {link}")
    updated = re.search(r"^updated:\s*['\"]?(\d{4}-\d\d-\d\d)", texts.get("System/Now.md", ""), re.MULTILINE)
    if updated and ((today or date.today()) - date.fromisoformat(updated[1])).days > NOW_DAYS:
        found["Out of date"].append(f"System/Now.md, last updated {updated[1]}")
    for rels in titles.values():
        if len(rels) > 1:
            found["Two notes with one title"].append(" and ".join(rels))
    for name, claimed in names.items():
        others = claimed | (set(titles.get(name, [])) - redirects)
        if len(others) > 1:
            found["One name for two notes"].append(f"{name}: " + " and ".join(sorted(others)))
    return {kind: sorted(items) for kind, items in sorted(found.items())}


def write_health(root: Path, found: dict[str, list[str]], today: str | None = None) -> bool:
    """Rewrite the health note if the list changed (else Git would see a new version every hour)."""
    lines = ["# Vault Health", "", "Written by Oni's keeper. Fix the note, not this list: it is rewritten.", ""]
    if not found:
        lines.append("Nothing to fix.")
    for kind, items in found.items():
        lines += [f"## {kind} ({len(items)})", "", *(f"- {i}" for i in items[:40])]
        if len(items) > 40:
            lines.append(f"- and {len(items) - 40} more")
        lines.append("")
    body = "\n".join(lines).rstrip() + "\n"
    path = root / HEALTH
    if path.exists() and strip_frontmatter(path.read_text()) == body:
        return False
    path.write_text(f"---\noni: true\ntype: health\nupdated: {today or date.today().isoformat()}\n---\n{body}")
    return True


def keep(root: Path, log_change: Callable[[str], None]) -> list[tuple[str, str]]:
    """The hourly job: tidy, say so in the Write-back Log, and refresh the health note."""
    if not organized(root):
        return []
    if not _git_is_busy(root):
        one_date(root)
    moved = tidy(root)
    if moved:
        shown = "; ".join(f"{a} → {b}" for a, b in moved[:10]) + (f" and {len(moved) - 10} more" if len(moved) > 10 else "")
        log_change(f"keeper moved {len(moved)} misplaced note(s): {shown}")
    write_health(root, check(root))
    return moved


def main() -> int:
    cli = argparse.ArgumentParser(description="Check an organized Vault, and with --tidy move misplaced notes home.")
    cli.add_argument("vault", type=Path)
    cli.add_argument("--tidy", action="store_true")
    args = cli.parse_args()
    if not organized(args.vault):
        print("This vault does not use the organized layout.")
        return 2
    if args.tidy:
        for a, b in tidy(args.vault):
            print(f"moved {a} → {b}")
    found = check(args.vault)
    for kind, items in found.items():
        print(f"{kind}: {len(items)}")
        for item in items[:10]:
            print(f"  {item}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

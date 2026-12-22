"""Select the organized layout only in a vault that already uses it. Never migrate on startup."""

from pathlib import Path

# What a new note is about -> its folder. Anything else is a general subject.
HOMES = {"person": "People", "project": "Projects", "course": "Courses", "life": "Life"}


def organized(root: Path) -> bool:
    return (root / "System/Guide.md").is_file() and (root / "Subjects").is_dir()


def folder(root: Path, relative: str) -> Path:
    target = root / relative if organized(root) else root
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Vault folder points outside the vault")
    return target

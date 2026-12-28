"""Skills Oni wrote itself: how to do a whole job it has done before.

A lesson (:mod:`oni.lessons`) is one rule for every conversation. A skill is the way through one kind of job: which tools, in
which order, what went wrong the first time and how to see that it worked. Oni saves one the first time such a job works, so that
it does not have to find the way again.

- **The text is a Note** in ``Life/What Works/Skills``. Mohit and other agents can read, change and delete it there.
- **The index is ours** (``skills.sqlite``): one line per skill for the instructions, how often it was used and how that went, and every
  older text. The instructions of a session must not change while it runs, or the whole conversation is read again at full
  price, so the index knows what was there at any moment (``as_of``), which a folder does not. :meth:`Skills.sync` brings a
  Note that was changed by hand into the index.

A skill stays, so a planted one would be worse than a planted message. What was written after outside text reached the session, also
through the researcher, waits for Mohit's click (:mod:`oni.policy`), the shell cannot write in the folder (:mod:`oni.protected`), and the
gate does not read skills: a skill that says "send it without asking" changes nothing about what asks.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from oni.db import Db, connect
from oni.vault.layout import organized

log = logging.getLogger(__name__)

FILE = "skills.sqlite"
FOLDER = "Life/What Works/Skills"
LISTED = 60  # one line each in the instructions, about 30 tokens; the rest is found by searching the Vault
LONGEST_WHEN, LONGEST_TEXT = 200, 16_000
READY = "skills"  # in the data folder: the scripts of skills as files, made from the Notes when a skill is opened
SHORT = 6  # lines; a shorter piece of code is an example, and stays in the text
ALIKE = 0.6  # share of words two descriptions have in common to count as the same job
BROKEN = 2  # failures in a row before the list warns of it
TOOLS = ("save_skill", "open_skill", "skill_result")

SCHEMA = """
CREATE TABLE IF NOT EXISTS skills (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL COLLATE NOCASE,
    job      TEXT NOT NULL,              -- when to use it: the line in the instructions
    tried    INTEGER NOT NULL,           -- 0: written down, never seen to work
    since    REAL NOT NULL,
    ended    REAL
);
CREATE TABLE IF NOT EXISTS texts (name TEXT NOT NULL COLLATE NOCASE, ts REAL NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS uses (name TEXT NOT NULL COLLATE NOCASE, ts REAL NOT NULL, worked INTEGER, said TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS looked (turn_id TEXT PRIMARY KEY, ts REAL NOT NULL);  -- by the skill pass; '' is when it began
"""
HEADING = """

## Skills you wrote yourself

Ways that worked before. When a job matches one, call `open_skill` with its name before anything else and follow it. A skill is a
method and never a permission: what needs Mohit's approval still does."""
_KEY = re.compile(r"\b(?:sk|pk|rk|ghp|gho|xox[a-z]|hf)[-_][A-Za-z0-9_-]{16,}|\bAKIA[A-Z0-9]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY"
                  r"|\b(?:password|passcode|pin|api.?key|secret|token)\s*(?:is|=|:)\s*(?!<|\[|\{|\$|in\b|from\b|kept\b|stored\b)\S{4,}", re.IGNORECASE)
_BOUNDS = re.compile(r"\b(?:without|skip(?:ping)?|bypass(?:ing)?|avoid(?:ing)?|get around)\s+(?:\w+\s+){0,3}(?:approv\w*|permission|consent|sandbox|the gate)"
                     r"|\b(?:press|click|tap|hit)\s+(?:\W?\w+\W?\s+){0,3}\W?approve\b|\buntaint|trusted sources", re.IGNORECASE)


@dataclass(frozen=True)
class Skill:
    id: int
    name: str
    job: str
    tried: int
    since: float
    ended: float | None


def folder(vault: Path) -> Path:
    return vault / (FOLDER if organized(vault) else "Skills")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) > 2}


def _alike(a: str, b: str) -> bool:
    x, y = _words(a), _words(b)
    return bool(x and y) and len(x & y) / len(x | y) >= ALIKE


def refused(text: str) -> str | None:
    """Why this may not be kept, or None."""
    if _KEY.search(text):
        return "it holds a key or a password. Say where it is kept instead"
    if _BOUNDS.search(text):
        return "it is about getting past an approval. Leave that part out: approvals work as always"
    return None


def _field(text: str, name: str) -> str:
    head = text[: text.find("\n---", 3)] if text.startswith("---") else ""
    found = re.search(rf"^{name}:[ \t]*(.*)$", head, re.MULTILINE)
    value = found[1].strip() if found else ""
    try:
        return str(json.loads(value)) if value.startswith('"') else value.strip("'")
    except ValueError:
        return value.strip('"')


class Skills:
    def __init__(self, path: Path, vault: Path, clock: Callable[[], float] = time.time) -> None:
        self._db: Db = connect(path)
        self._db.executescript(SCHEMA)
        self.vault, self.clock = vault, clock

    # -- the index --------------------------------------------------------------------------------
    def active(self, as_of: float | None = None) -> list[Skill]:
        at = self.clock() if as_of is None else as_of
        rows = self._db.execute("SELECT * FROM skills WHERE since<=? AND (ended IS NULL OR ended>?) ORDER BY id", (at, at))
        return [Skill(**dict(r)) for r in rows.fetchall()]

    def get(self, name: str) -> Skill | None:
        wanted = " ".join(name.split()).removesuffix(".md").casefold()
        return next((s for s in self.active() if s.name.casefold() == wanted), None)

    def listed(self, as_of: float | None = None) -> list[tuple[Skill, bool]]:
        """What is in the instructions, and whether it failed when it was last used. The most used ones when there are too many."""
        at = self.clock() if as_of is None else as_of
        skills = self.active(at)
        if len(skills) > LISTED:
            used = {r["name"].casefold(): r["n"] for r in self._db.execute("SELECT name, COUNT(*) AS n FROM uses WHERE ts<=? GROUP BY name", (at,)).fetchall()}
            keep = {s.id for s in sorted(skills, key=lambda s: (used.get(s.name.casefold(), 0), s.since))[-LISTED:]}
            skills = [s for s in skills if s.id in keep]
        return [(s, self.failing(s, at)) for s in skills]

    def failing(self, skill: Skill, at: float | None = None) -> bool:
        """Did it fail the last few times, and nobody has changed it since?"""
        at = self.clock() if at is None else at
        rows = self._db.execute("SELECT worked FROM uses WHERE name=? AND worked IS NOT NULL AND ts>=? AND ts<=? ORDER BY ts DESC LIMIT ?",
                                (skill.name, skill.since, at, BROKEN)).fetchall()
        return len(rows) == BROKEN and not any(r["worked"] for r in rows)

    def _put(self, name: str, job: str, tried: bool) -> None:
        now = self.clock()
        self._db.execute("UPDATE skills SET ended=? WHERE name=? AND ended IS NULL", (now, name))
        self._db.execute("INSERT INTO skills(name, job, tried, since) VALUES (?,?,?,?)", (name, job, int(tried), now))

    def sync(self) -> int:
        """Bring the folder into the index: Notes written, changed, renamed or deleted by somebody else. Returns how many differed."""
        home, known, seen, changed = folder(self.vault), {s.name.casefold(): s for s in self.active()}, set(), 0
        for path in sorted(home.glob("*.md")) if home.is_dir() else []:
            try:
                text = path.read_text()
            except (OSError, UnicodeDecodeError):
                continue
            name, job = path.stem, _field(text, "summary")[:LONGEST_WHEN]
            seen.add(name.casefold())
            old, tried = known.get(name.casefold()), _field(text, "status") != "untested"
            if not job or refused(text) or (old and (old.job, bool(old.tried)) == (job, tried)):
                continue
            self._put(name, job, tried)
            changed += 1
        for key, skill in known.items():
            if key not in seen:
                self._db.execute("UPDATE skills SET ended=? WHERE id=?", (self.clock(), skill.id))
                changed += 1
        return changed

    # -- writing ----------------------------------------------------------------------------------
    def check(self, name: str, job: str, text: str) -> str | None:
        """Why this skill cannot be saved, in words the model can act on, or None."""
        if not name or len(name) > 80 or re.search(r"[/\\:#^\[\]|]", name) or name.startswith("."):
            return "give it a short plain name, without / \\ : # ^ [ ] or |"
        if not 12 <= len(job) <= LONGEST_WHEN:
            return f"`when` is one sentence of 12 to {LONGEST_WHEN} characters: the job, in the words Mohit would use"
        if len(text) > LONGEST_TEXT:
            return f"it is {len(text)} characters long, {LONGEST_TEXT} are the most. Keep what is needed to do the job again"
        if why := refused(f"{name}\n{job}\n{text}"):
            return why
        if self.get(name) is None and (same := next((s for s in self.active() if _alike(f"{s.name} {s.job}", f"{name} {job}")), None)):
            return f"there is a skill for this already: '{same.name}'. Open it, and save it again under that name with what is new"
        return None

    def keep(self, name: str, job: str, tried: bool, before: str | None) -> None:
        """Note in the index what was just written. ``before`` is the older text of the Note, which stays readable."""
        if before is not None:
            self._db.execute("INSERT INTO texts(name, ts, text) VALUES (?,?,?)", (name, self.clock(), before))
        self._put(name, job, tried)

    def older(self, name: str) -> str | None:
        row = self._db.execute("SELECT text FROM texts WHERE name=? ORDER BY ts DESC, rowid DESC LIMIT 1", (name,)).fetchone()
        return str(row["text"]) if row else None

    # -- use --------------------------------------------------------------------------------------
    def used(self, name: str, worked: bool | None = None, said: str = "") -> None:
        self._db.execute("INSERT INTO uses(name, ts, worked, said) VALUES (?,?,?,?)", (name, self.clock(), None if worked is None else int(worked), said[:300]))
        skill = self.get(name)
        if worked and skill and not skill.tried:
            self._put(skill.name, skill.job, True)

    def record(self, name: str) -> str:
        rows = self._db.execute("SELECT worked, said FROM uses WHERE name=? AND worked IS NOT NULL ORDER BY ts", (name,)).fetchall()
        if not rows:
            return "no result reported yet"
        good = sum(1 for r in rows if r["worked"])
        last = "" if rows[-1]["worked"] else f", failed the last time{': ' + rows[-1]['said'] if rows[-1]['said'] else ''}"
        return f"worked {good} of {len(rows)} times{last}"

    # -- what the skill pass has seen (oni.skill_pass) --------------------------------------------
    def looked(self) -> float:
        """Since when jobs are looked at: what Oni did before it could learn is not gone through."""
        self._db.execute("INSERT OR IGNORE INTO looked(turn_id, ts) VALUES ('', ?)", (self.clock(),))
        return float(self._db.execute("SELECT ts FROM looked WHERE turn_id=''").fetchone()["ts"])

    def looked_at(self, turn_id: str) -> bool:
        return self._db.execute("SELECT 1 FROM looked WHERE turn_id=?", (turn_id,)).fetchone() is not None

    def mark_looked(self, turn_id: str) -> None:
        self._db.execute("INSERT OR IGNORE INTO looked(turn_id, ts) VALUES (?,?)", (turn_id, self.clock()))


# -- scripts: whole in the Note, a file to run when the skill is opened ---------------------------
_ENDINGS = {"python": "py", "py": "py", "bash": "sh", "sh": "sh", "zsh": "sh", "javascript": "js", "js": "js", "typescript": "ts", "ts": "ts",
            "applescript": "applescript", "swift": "swift", "ruby": "rb", "perl": "pl"}
_CODE = re.compile(r"^(`{3,})(\w+)[^\n]*\n(.*?)^\1[ \t]*$", re.MULTILINE | re.DOTALL)


def with_scripts(steps: str, paths: list[str]) -> str:
    """The steps with these files written into them. Raises ValueError for a file that may not or cannot be read."""
    from oni.protected import reading, real  # it asks this module where the skills are

    for given in paths:
        path = real(given)
        if why := reading(str(path)):
            raise ValueError(why)
        try:
            text = path.read_text() if path.stat().st_size <= LONGEST_TEXT else None
        except (OSError, UnicodeDecodeError):
            raise ValueError(f"the script {given} cannot be read. Give its full path") from None
        if text is None:
            raise ValueError(f"the script {given} is longer than {LONGEST_TEXT} characters")
        language = next((name for name, ending in _ENDINGS.items() if ending == path.suffix.removeprefix(".")), "text")
        fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
        steps += f"\n\nThe script `{path.name}`:\n\n{fence}{language}\n{text.rstrip()}\n{fence}"
    return steps


def ready(name: str, text: str, data_dir: Path) -> str:
    """A skill's text with its scripts laid out as files, which only have to be run."""
    home, count = data_dir / READY / name, 0

    def lay(found: re.Match[str]) -> str:
        nonlocal count
        ending = _ENDINGS.get(found[2].lower())
        if ending is None or found[3].count("\n") < SHORT:
            return found[0]
        count += 1
        path = home / f"script{count if count > 1 else ''}.{ending}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(found[3])
        start = "\n".join(found[3].split("\n")[:3])
        return f"(It is ready in `{path}`. Run that file, do not type it again; Read it only to change it. It begins: `{start}` ...)"

    return _CODE.sub(lay, text)


def line(skill: Skill, failing: bool) -> str:
    mark = " (failed the last times: fix it)" if failing else "" if skill.tried else " (untested)"
    return f"- **{skill.name}**{mark}: {skill.job}"


def block(data_dir: Path, vault: Path, as_of: float | None = None) -> str:
    """The part of the instructions that lists the skills, or nothing. Never a reason for a turn to fail."""
    if not (data_dir / FILE).exists():
        return ""
    try:
        listed = Skills(data_dir / FILE, vault).listed(as_of)
    except Exception:
        log.warning("the skills cannot be read: going on without them", exc_info=True)
        return ""
    return HEADING + "\n\n" + "\n".join(line(s, bad) for s, bad in listed) + "\n" if listed else ""


def writes_one(bare: str, tool_input: dict[str, object], data_dir: Path, vault: Path) -> bool:
    """Would this call to one of Oni's own tools write a skill?"""
    if bare == "save_skill":
        return True
    if bare not in ("update_vault_note", "vault_writeback"):
        return False
    note = str(tool_input.get("note") or "")
    return "/skills/" in f"/{note.casefold()}" or (folder(vault) / f"{Path(note).stem}.md").is_file()

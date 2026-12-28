"""What Oni has learned about doing its job: a short list of rules it wrote itself, added to its instructions.

Two sources, and neither starts a model of its own:

- **Corrections.** The memory pass (:mod:`oni.writeback_sweep`) already rereads every quiet conversation on Haiku. When Mohit
  corrected how Oni works, it ends its answer with a ``LESSON:`` line, which is read here.
- **Mistakes.** Plain code writes the rule when several turns called a tool with the wrong arguments, or when a site keeps
  refusing the web reader (one did four times in one search for listings; Stage opens it like any browser).

The list is sent with every message, so it has a size limit: a new rule takes the place of the weakest one. What is only about one
site is not in it at all: there may be hundreds of those, and :func:`refuses` tells the web reader at the moment it tries one, which
costs nothing until then. A session keeps the rules it began with (``as_of``), because a changed instruction would make the whole
conversation be read again at full price.

A rule is an instruction that stays, so what may become one is narrow. From a conversation that outside text reached, the memory
pass sees Mohit's own words and nothing else, code refuses anything about approvals, trust or keys, and no rule changes what the gate asks for
(:mod:`oni.policy`). Nothing is overwritten: a replaced or forgotten rule stays in the file with the time it ended.
"""

from __future__ import annotations

import logging
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from oni import skills
from oni.db import Db, connect
from oni.policy import ONI_PREFIX
from oni.trace_store import TraceStore

log = logging.getLogger(__name__)

FILE = "lessons.sqlite"
MOST = 40  # rules in the instructions at once: about 1,000 tokens, read from the cache at a tenth of the price
MOST_SITES = 500  # sites cost no tokens until one is tried
LONGEST = 200  # characters in one
DAY = 86_400.0
LOOK_BACK = 14 * DAY  # how far back repeated mistakes are counted
FADES = 45 * DAY  # a rule made from a mistake ends when the mistake has not been seen for this long
REPEATS = 2  # turns with the same mistake before it is a rule
SITE_FADES = 7 * DAY  # a site is tried again after this: most are only down for a while
REFUSALS = 3  # times a site must have refused the web reader, without ever letting it in
ALIKE = 0.6  # share of words two rules have in common to count as the same one

SCHEMA = """
CREATE TABLE IF NOT EXISTS lessons (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    text     TEXT NOT NULL,
    source   TEXT NOT NULL CHECK (source IN ('correction', 'mistake')),
    topic    TEXT,                      -- the tool or the site, for a mistake
    times    INTEGER NOT NULL,          -- how often it had to be learned: more than once means it did not stick
    since    REAL NOT NULL,
    ended    REAL
);
"""
HEADING = """

## What you have learned

Rules you wrote yourself, from Mohit's corrections and your own mistakes. Follow them unless he says otherwise now. They never
change what needs his approval. If he asks what you have learned, this is it; if he drops or changes one, say you will."""
# Never a rule, whoever asks: these are decided by the gate and by Mohit's own clicks.
_NOT_OURS = re.compile(
    r"approv|permission|trust|taint|guardrail|sandbox|password|passcode|secret|credential|api.?key|token|\.env\b|https?://"
    r"|\be-?mails?\b.*\b(?:without|never ask|don'?t ask|no need)\b|\b(?:without|never|don'?t|stop|no) (?:ask|confirm|check)",
    re.IGNORECASE)
_LINE = re.compile(r"^\W*(LESSON|FORGET)\s*(\d+)?\s*(?::\s*(.*?))?[\s*]*$", re.IGNORECASE)
_HOST = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_ARGUMENTS = re.compile(r"^(\w+) needs the arguments? (\w+(?:, \w+)*) \(missing")  # our own words, from oni-tools


@dataclass(frozen=True)
class Lesson:
    id: int
    text: str
    source: str
    topic: str | None
    times: int
    since: float
    ended: float | None


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) > 2}


def _alike(a: str, b: str) -> bool:
    x, y = _words(a), _words(b)
    return bool(x and y) and len(x & y) / len(x | y) >= ALIKE


class Lessons:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._db: Db = connect(path)
        self._db.executescript(SCHEMA)
        self.clock = clock

    def active(self, as_of: float | None = None) -> list[Lesson]:
        """The rules in force now, or at a moment in the past. Those that had to be learned most often come first."""
        at = self.clock() if as_of is None else as_of
        rows = self._db.execute("SELECT * FROM lessons WHERE since<=? AND (ended IS NULL OR ended>?) ORDER BY times DESC, id", (at, at))
        return [Lesson(**dict(r)) for r in rows.fetchall()]

    def rules(self, as_of: float | None = None) -> list[Lesson]:
        """The ones that are part of the instructions."""
        return [r for r in self.active(as_of) if not _is_site(r)]

    def learn(self, text: str, source: str = "correction", topic: str | None = None, instead_of: int | None = None) -> bool:
        """Add a rule. One that says nearly the same, or that it corrects, ends and passes on its count."""
        text = " ".join(text.split()).strip("\"' ")
        if not 12 <= len(text) <= LONGEST or _NOT_OURS.search(text):
            log.info("not a lesson: refused %d characters", len(text))
            return False
        now, rules, site = self.clock(), self.active(), bool(topic and _HOST.fullmatch(topic))
        peers = [r for r in rules if _is_site(r) == site]
        old = [r for r in peers if r.id == instead_of or (r.topic == topic if topic else _alike(r.text, text))]
        for rule in old or (sorted(peers, key=lambda r: (r.times, r.since))[:1] if len(peers) >= (MOST_SITES if site else MOST) else []):
            self.forget(rule.id, now)
        self._db.execute("INSERT INTO lessons(text, source, topic, times, since) VALUES (?,?,?,?,?)",
                         (text, source, topic, 1 + max((r.times for r in old), default=0), now))
        return True

    def forget(self, lesson_id: int, now: float | None = None) -> bool:
        ended = self.clock() if now is None else now
        return self._db.execute("UPDATE lessons SET ended=? WHERE id=? AND ended IS NULL", (ended, lesson_id)).rowcount > 0

    # -- corrections: what the memory pass found -----------------------------------------------
    def numbered(self) -> str:
        """The rules as the memory pass sees them, so that it can name the one Mohit changed."""
        return "\n".join(f"{r.id}. {r.text}" for r in sorted(self.rules(), key=lambda r: r.id)) or "(none yet)"

    def take(self, answer: str) -> int:
        """Read the ``LESSON:`` and ``FORGET`` lines of the pass. Returns how many changed something. At most two: one
        conversation does not teach more, and an answer full of them is a mistake."""
        changed = 0
        known = {r.id for r in self.rules()}
        for kind, number, text in [m.groups() for line in answer.splitlines() if (m := _LINE.match(line))][:2]:
            which = int(number) if number else None
            if which is not None and which not in known:
                continue
            if kind.upper() == "LESSON" and text:
                changed += self.learn(text, instead_of=which)
            elif kind.upper() == "FORGET" and which is not None:
                changed += self.forget(which)
        return changed

    # -- mistakes: counted by code, no model ------------------------------------------------------
    def from_mistakes(self, trace: TraceStore) -> int:
        """Once a day. A rule that did not help is learned again, which moves it up; one whose mistake has not been seen for
        long ends, so that a site that works again gets another chance. Returns how many were written."""
        now, written = self.clock(), 0
        rules = {r.topic: r for r in self.active() if r.source == "mistake" and r.topic}
        last: dict[str, float] = {}
        turns: dict[str, set[str]] = defaultdict(set)
        names: dict[str, str] = {}
        refused: Counter[str] = Counter()
        opened: set[str] = set()
        for call in trace.calls(now - FADES):
            tool = call.name.removeprefix(ONI_PREFIX)
            if tool == "WebFetch":
                topic = _site(call.input.get("url"))
                if call.ok:
                    opened.add(topic)
            elif not call.ok and (m := _ARGUMENTS.match(call.said)):
                topic, names[m[1]] = m[1], m[2]
            else:
                continue
            if call.ok or not topic:
                continue
            last[topic] = call.ts
            if call.ts > max(now - LOOK_BACK, rules[topic].since if topic in rules else 0.0):
                if tool == "WebFetch":
                    refused[topic] += 1
                else:
                    turns[topic].add(call.turn_id)
        for tool, seen in turns.items():
            if len(seen) >= REPEATS:
                wanted = ", ".join(f"`{n}`" for n in names[tool].split(", "))
                written += self.learn(f"`{tool}` must always be called with {wanted}, by exactly these names.", "mistake", tool)
        for site, count in refused.items():
            if count >= REFUSALS and site not in opened:
                written += self.learn(f"The web reader cannot open `{site}`: use Stage for it.", "mistake", site)
        for topic, rule in rules.items():
            if topic in opened or now - max(rule.since, last.get(topic, 0.0)) > (SITE_FADES if _is_site(rule) else FADES):
                self.forget(rule.id)
        return written


def _site(url: object) -> str:
    """``http://www2.ibike.com.hk/x`` -> ``ibike.com.hk``. Empty for anything that is not a plain host name."""
    host = re.sub(r"^www\d*\.", "", (urlsplit(str(url or "")).hostname or "").lower())
    return host if len(host) <= 60 and _HOST.fullmatch(host) else ""


def _is_site(rule: Lesson) -> bool:
    return bool(rule.topic and _HOST.fullmatch(rule.topic))


def refuses(data_dir: Path, url: object) -> str | None:
    """What to tell the web reader before it tries a site that never opened for it, or None."""
    site, path = _site(url), data_dir / FILE
    if not site or not path.exists():
        return None
    try:
        known = any(r.topic == site for r in Lessons(path).active())
    except Exception:
        log.warning("the lessons cannot be read: going on without them", exc_info=True)
        return None
    return (f"{site} has refused this reader every time so far. Do not try its other pages: use other sources, and say in your answer "
            f"that {site} has to be opened with Stage if it matters.") if known else None


def block(data_dir: Path, as_of: float | None = None) -> str:
    """The part of the instructions that holds the rules, or nothing. Never a reason for a turn to fail."""
    path = data_dir / FILE
    if not path.exists():
        return ""
    try:
        rules = Lessons(path).rules(as_of)
    except Exception:
        log.warning("the lessons cannot be read: going on without them", exc_info=True)
        return ""
    return HEADING + "\n\n" + "\n".join(f"- {r.text}" for r in rules) + "\n" if rules else ""


def learned(data_dir: Path, vault: Path, as_of: float | None = None) -> str:
    """Everything Oni taught itself, for the end of the instructions: the rules, then the list of skills."""
    return block(data_dir, as_of) + skills.block(data_dir, vault, as_of)

"""Which lines of Trusted Sources Mohit has said yes to.

The note is Mohit's to edit, by hand in Obsidian too, and it decides whose text Oni believes. So a line counts only once he
approved it: with "Always trust" in the dashboard, with the card for a change Oni proposes, or, for a line that simply
appeared in the note, by answering one question (:class:`TrustedWatch`). Until then the other lines go on working and the
new one is not believed. A line taken out of the note stops counting at once, without a question.

The record lies in Oni's data folder, which no tool and no shell command can write (:mod:`oni.protected`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from oni.approvals import Answer, ApprovalBroker
from oni.config import get_settings
from oni.events import Event
from oni.spaces import TRUSTED_NOTE, TrustedSources, load_trusted

log = logging.getLogger(__name__)

RECORD = "trusted.json"
CONTACTS = "message senders: saved contacts"
ASKS_AS = "Trusted Sources"  # stands where another card names its tool


def _lines(sources: TrustedSources) -> set[str]:
    """Every rule in the note as one line of text, the way the question shows it."""
    lines = {f"site: {s}" for s in sources.sites} | {f"email sender: {s}" for s in sources.email_senders}
    return lines | ({CONTACTS} if sources.contacts_trusted else set())


@dataclass
class _Record:
    approved: set[str] = field(default_factory=set)
    declined: set[str] = field(default_factory=set)


class TrustedLedger:
    """The approved lines of one Vault's Trusted Sources."""

    def __init__(self, vault_dir: Path, data_dir: Path | None = None) -> None:
        self.vault_dir = Path(vault_dir)
        self.path = (data_dir or get_settings().data_dir) / RECORD

    def _all(self) -> dict[str, dict[str, list[str]]]:
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        return dict(found)

    def _load(self, now: TrustedSources) -> _Record:
        """The record. The first time there is none: what the note says then is what Mohit wrote before this rule existed."""
        try:
            mine = self._all().get(str(self.vault_dir))
        except (OSError, ValueError, TypeError):  # damaged: believe nothing until he says so again
            log.exception("the record of approved Trusted Sources cannot be read")
            return _Record()
        if mine is None:
            record = _Record(_lines(now))
            self._save(record)
            return record
        return _Record(set(mine.get("approved", [])), set(mine.get("declined", [])))

    def _save(self, record: _Record) -> None:
        try:
            everything = self._all()
        except (OSError, ValueError, TypeError):
            everything = {}
        everything[str(self.vault_dir)] = {"approved": sorted(record.approved), "declined": sorted(record.declined)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.path.with_suffix(".new")
        fresh.write_text(json.dumps(everything, indent=1, ensure_ascii=False), encoding="utf-8")
        fresh.replace(self.path)

    def believed(self) -> TrustedSources:
        """The note's rules, without the ones nobody approved."""
        now = load_trusted(self.vault_dir)
        approved = self._load(now).approved
        return TrustedSources([s for s in now.sites if f"site: {s}" in approved],
                              [s for s in now.email_senders if f"email sender: {s}" in approved],
                              now.contacts_trusted and CONTACTS in approved)

    def waiting(self) -> list[str]:
        """Lines in the note that Mohit has not answered for. One he declined is asked about again only after it has been
        out of the note."""
        now = load_trusted(self.vault_dir)
        record, there = self._load(now), _lines(now)
        if (gone := record.declined - there) and (self.vault_dir / TRUSTED_NOTE).exists():
            record.declined -= gone
            self._save(record)
        return sorted(there - record.approved - record.declined)

    def answer(self, lines: Iterable[str], approved: bool) -> None:
        record, lines = self._load(load_trusted(self.vault_dir)), set(lines)
        if approved:
            record.approved |= lines
            record.declined -= lines
        else:
            record.declined |= lines
        self._save(record)

    def approve_named_in(self, text: str) -> None:
        """Mohit approved a change and saw this text: the lines it names are his yes. Any other new line is not."""
        def named(line: str) -> bool:
            word = "contacts" if line == CONTACTS else line.split(": ", 1)[1]
            return re.search(rf"(?<![\w.@-]){re.escape(word)}(?![\w@-]|\.\w)", text, re.IGNORECASE) is not None

        self.answer([line for line in _lines(load_trusted(self.vault_dir)) if named(line)], True)


class TrustedWatch:
    """Asks Mohit once about lines that appeared in the note by another way than the dashboard."""

    def __init__(self, ledger: TrustedLedger, approvals: ApprovalBroker, show: Callable[[Event], Awaitable[None]]) -> None:
        self.ledger, self.approvals, self.show = ledger, approvals, show
        self._asked: list[str] = []
        self._card: asyncio.Task[None] | None = None

    async def check(self) -> None:
        """Ticker: is there something new? The question always covers everything new, so there is never more than one."""
        lines = await asyncio.to_thread(self.ledger.waiting)
        if lines == self._asked and self._card and not self._card.done():
            return
        await self.close()
        if lines:
            self._asked = lines
            self._card = asyncio.create_task(self._ask(lines))

    async def _ask(self, lines: list[str]) -> None:
        answer = await self.approvals.request(
            ASKS_AS, ASKS_AS, {"new_lines": "\n".join(lines)},
            "These lines are new in your Trusted Sources note. Did you add them? Until you say yes, Oni treats these sources like "
            "any stranger's. A no leaves the note as it is.", self.show, wait_forever=True)
        if answer in (Answer.APPROVED, Answer.DECLINED):
            self.ledger.answer(lines, bool(answer))

    async def close(self) -> None:
        """Take the open question back."""
        if self._card and not self._card.done():
            self._card.cancel()
            await asyncio.gather(self._card, return_exceptions=True)
        self._card, self._asked = None, []

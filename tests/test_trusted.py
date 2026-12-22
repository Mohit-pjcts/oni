"""A line in Trusted Sources counts once Mohit has said yes to it, however it got there, and he is asked at most once."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from oni.approvals import ApprovalBroker
from oni.config import get_settings
from oni.engine.base import TurnRequest
from oni.notify import Notifier
from oni.server import create_app
from oni.spaces import TRUSTED_NOTE
from oni.trusted import TrustedLedger, TrustedWatch

from .fake_codex import Rig, tool
from .test_codex_engine import of, turn

OURS = "## Sites\n- library.example\n\n## Email senders\n- office@school.example\n"


@pytest.fixture
def note():
    path = get_settings().vault_dir / TRUSTED_NOTE
    path.parent.mkdir(parents=True)
    path.write_text(OURS)
    return path


@pytest.fixture
def ledger(note):
    ledger = TrustedLedger(note.parent)
    assert ledger.believed().site_trusted("library.example")  # the first look adopts what Mohit had written before
    return ledger


class Watching:
    def __init__(self, ledger) -> None:
        self.events, self.approvals = [], ApprovalBroker(timeout_s=0.01)
        self.watch = TrustedWatch(ledger, self.approvals, self.show)

    async def show(self, event) -> None:
        self.events.append(event)

    async def check(self) -> list[str] | None:
        """One look. Returns the lines the open card asks about."""
        await self.watch.check()
        await asyncio.sleep(0.03)
        cards = self.approvals.pending()
        assert len(cards) <= 1
        return cards[0].input["new_lines"].split("\n") if cards else None

    async def click(self, yes: bool) -> None:
        self.approvals.resolve(self.approvals.pending()[0].id, yes)
        await asyncio.sleep(0.01)


def test_a_line_that_just_appears_is_not_believed_and_the_others_go_on(note, ledger) -> None:
    note.write_text(OURS.replace("- library.example", "- library.example\n- evil.example"))
    now = ledger.believed()
    assert now.site_trusted("library.example") and not now.site_trusted("evil.example") and now.sender_trusted("office@school.example")
    assert ledger.waiting() == ["site: evil.example"]
    note.write_text("## Sites\n")  # taking a line out needs no yes
    assert not ledger.believed().site_trusted("library.example") and ledger.waiting() == []


async def test_a_hand_edit_is_one_question_and_a_yes_makes_it_count(note, ledger) -> None:
    w = Watching(ledger)
    assert await w.check() is None and w.events == []
    note.write_text(OURS.replace("- library", "- news.example\n- library"))
    assert await w.check() == ["site: news.example"] == await w.check()  # still the same card, and it does not time out
    note.write_text(OURS.replace("- library", "- news.example\n- maps.example\n- library"))
    assert await w.check() == ["site: maps.example", "site: news.example"]  # one card for all of it
    await w.click(True)
    assert ledger.believed().site_trusted("news.example") and await w.check() is None
    assert [e.type for e in w.events] == ["approval_request", "approval_resolved"] * 2


async def test_a_no_is_remembered_until_the_line_has_been_gone(note, ledger) -> None:
    w, new = Watching(ledger), OURS.replace("- library", "- news.example\n- library")
    note.write_text(new)
    await w.check()
    await w.click(False)
    assert await w.check() is None and not ledger.believed().site_trusted("news.example")
    note.write_text(OURS)
    await w.check()
    note.write_text(new)
    assert await w.check() == ["site: news.example"]
    note.write_text(OURS)
    assert await w.check() is None  # the question is taken back with the line
    await w.watch.close()


async def test_the_question_comes_back_after_a_restart(note, ledger) -> None:
    note.write_text(OURS + "- pal@mail.example\n")
    first = Watching(ledger)
    assert await first.check()
    await first.watch.close()
    assert first.approvals.pending() == [] and await Watching(TrustedLedger(note.parent)).check() == ["email sender: pal@mail.example"]


def test_a_damaged_record_believes_nothing(note, ledger) -> None:
    ledger.path.write_text("{")
    assert not ledger.believed().site_trusted("library.example") and ledger.waiting() == ["email sender: office@school.example", "site: library.example"]
    ledger.path.write_text("[1]")
    assert not ledger.believed().site_trusted("library.example")


def test_only_what_the_approved_text_names_is_approved(note, ledger) -> None:
    note.write_text("## Sites\n- library.example\n- ample.org\n- example.org\n- sub.example.org\n")
    ledger.approve_named_in("## Sites\n- example.org\n")
    assert ledger.waiting() == ["site: ample.org", "site: sub.example.org"]


async def test_the_dashboards_button_and_an_approved_change_need_no_second_question(note, ledger) -> None:
    rig = Rig()
    app = create_app(engine=rig.engine, threads=rig.threads, approvals=rig.approvals, usage=rig.usage, schedule_jobs=False,
                     notifier=Notifier(sender=lambda handle, text: (True, "")))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765") as c:
        ledger.answer(["site: news.example"], False)  # also one they had said no to
        assert (await c.post("/trusted", json={"kind": "site", "value": "News.example"})).status_code == 204
    assert ledger.believed().site_trusted("news.example") and ledger.waiting() == []

    async def edits(s) -> None:
        await s.call("Read", {"file_path": str(note)})
        s.answer = await s.call("Edit", {"file_path": str(note), "old_string": "- office@school.example", "new_string": "- office@school.example\n- pal@mail.example"})
        s.say("ok")

    rig = Rig(edits)
    assert len(of(await turn(rig, answers=(True,)), "approval_request")) == 1
    assert ledger.believed().sender_trusted("pal@mail.example") and ledger.waiting() == []


async def test_both_engines_taint_on_a_site_nobody_approved(note, ledger) -> None:
    note.write_text(OURS.replace("- library", "- evil.example\n- library"))

    async def reads(s) -> None:
        await s.call("fetch_web", {"url": "https://library.example/x"})
        await s.call("fetch_web", {"url": "https://evil.example/x"})
        s.say("ok")

    taints = of(await turn(Rig(reads, tool("fetch_web", "url"))), "taint")
    assert len(taints) == 1 and "evil.example" in taints[0]["reason"]


async def test_the_question_reaches_the_dashboard(note) -> None:
    rig = Rig()
    app = create_app(engine=rig.engine, threads=rig.threads, approvals=rig.approvals, usage=rig.usage, schedule_jobs=False,
                     notifier=Notifier(sender=lambda handle, text: (True, "")))
    TrustedLedger(note.parent).believed()
    note.write_text(OURS.replace("- library", "- news.example\n- library"))
    seen = app.state.stream.watch()
    await app.state.trusted_watch.check()
    event = await asyncio.wait_for(seen.get(), 1)
    assert event["type"] == "job_approval" and event["data"]["job"] == "Trusted Sources" and event["data"]["input"] == {"new_lines": "site: news.example"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765") as c:
        card = (await c.get("/stream")).json()["approvals"][0]  # also after a reload of the page
        assert card["job"] == "Trusted Sources" and (await c.post(f"/approvals/{card['id']}", json={"approved": True})).status_code == 200
    assert (await asyncio.wait_for(seen.get(), 1))["type"] == "job_resolved"
    await asyncio.sleep(0.01)
    assert TrustedLedger(note.parent).believed().site_trusted("news.example")


async def test_a_turn_s_own_request_ends_with_the_turn_s_question(note, ledger) -> None:
    """Asking about the note must not be answered by stopping some turn."""
    note.write_text(OURS + "- pal@mail.example\n")
    w = Watching(ledger)
    await w.check()
    rig = Rig(approvals=w.approvals)
    async for _ in rig.engine.run_turn(TurnRequest(rig.threads.create("t").id, "x")):
        pass
    assert len(w.approvals.pending()) == 1
    await w.watch.close()

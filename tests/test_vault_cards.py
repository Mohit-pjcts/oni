import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from oni import vault_cards
from oni.jobs import JobResult
from oni.vault import Vault
from oni.vault.index import card, strip_frontmatter


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    for folder in ("System", "Subjects", "People"):
        (root / folder).mkdir(parents=True)
    (root / "System/Guide.md").write_text("---\ntype: guide\n---\n")
    reply = SimpleNamespace(result=JobResult("done", "{}"), prompts=[], during=lambda: None)

    async def job(*_a, prompt, allowlist, **_kw):
        assert allowlist == ()
        reply.prompts.append(prompt)
        reply.during()
        return reply.result

    monkeypatch.setattr(vault_cards, "run_job", job)
    writer = vault_cards.CardWriter(Vault(root), None, None, None, tmp_path / "cards.sqlite")
    return root, writer, reply


def put(root, name, text="Climbs. Friends say Annie.", head="oni: true\ntype: person\ntags:\n- x\n"):
    path = root / "People" / f"{name}.md"
    path.write_text(f"---\n{head}---\n{text}\n")
    os.utime(path, (1, 1))
    return path


def answer(reply, **cards):
    reply.result = JobResult("done", "Here: " + json.dumps({k[1:]: v for k, v in cards.items()}))


def test_writes_a_missing_summary_and_leaves_the_rest(world):
    root, writer, reply = world
    path = put(root, "Ann")
    put(root, "Mine", head="type: person\n")  # not an agent's note
    put(root, "Bea", head='oni: true\nsummary: "Has one."\n')
    put(root, "Week 1", head="oni: true\ntype: lecture\n")
    answer(reply, _0={"summary": "A climber: \"Ann\".", "aliases": ["Annie", "Bea", "Invented"]})
    assert asyncio.run(writer.run()) == 1
    assert card(path.read_text()) == (["Annie"], 'A climber: "Ann".')
    assert "tags:\n- x\n" in path.read_text() and strip_frontmatter(path.read_text()) == "Climbs. Friends say Annie.\n"
    assert "Mine" not in reply.prompts[0] and "[[Ann]]" in (root / "System/Write-back Log.md").read_text()
    os.utime(path, (1, 1))
    assert asyncio.run(writer.run()) == 0 and len(reply.prompts) == 1


def test_a_changed_note_is_redone_unless_its_writer_did(world):
    root, writer, reply = world
    put(root, "Ann", head='oni: true\nsummary: "Climbs."\naliases: [Old]\n')
    assert writer.due() == []  # first seen: taken as true
    path = put(root, "Ann", "Stopped climbing.", 'oni: true\nsummary: "Climbs."\naliases: [Old]\n')
    answer(reply, _0={"summary": "Used to climb.", "aliases": []})
    assert asyncio.run(writer.run()) == 1 and card(path.read_text()) == (["Old"], "Used to climb.")
    put(root, "Ann", "Climbs again.", 'oni: true\nsummary: "Climbs again."\n')
    assert writer.due() == []


@pytest.mark.parametrize("bad", ["", "Call 12345678", "See https://x.y", "a@b.co writes", "x" * 300])
def test_a_bad_summary_is_dropped_and_not_asked_for_again(world, bad):
    root, writer, reply = world
    before = put(root, "Ann").read_text()
    answer(reply, _0={"summary": bad})
    assert asyncio.run(writer.run()) == 0 and (root / "People/Ann.md").read_text() == before
    assert writer.due() == []


def test_waits_when_deferred_and_never_overwrites_a_newer_edit(world):
    root, writer, reply = world
    path = put(root, "Ann")
    reply.result = JobResult("deferred")
    assert asyncio.run(writer.run()) == 0 and len(writer.due()) == 1
    answer(reply, _0={"summary": "A climber."})
    reply.during = lambda: path.write_text("---\noni: true\n---\nNewer\n")
    assert asyncio.run(writer.run()) == 0 and path.read_text().endswith("Newer\n")

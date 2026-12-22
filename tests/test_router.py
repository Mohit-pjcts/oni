"""The Space router: pinned, alias match, sticky, learned examples, model tie-break, suggestions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path

import numpy as np
import pytest

from oni.router import SpaceRouter
from oni.spaces import NO_SPACE, SpaceRegistry
from oni.threads import ThreadStore


class BagEmbedder:
    """Deterministic bag-of-words vectors: same words, same direction."""

    loaded = True

    def encode(self, texts):
        out = np.zeros((len(texts), 256), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"[a-z0-9]+", t.lower()):
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


@pytest.fixture
def setup(tmp_path: Path):
    v = tmp_path / "vault"
    for sid, aliases, desc in (("MATH9100", ["calculus"], "multivariable calculus course"),
                               ("Lisbon Trip", ["Lisbon"], "winter trip planning"),
                               ("Oni", [], "building the assistant")):
        (v / sid).mkdir(parents=True)
        (v / sid / "Home.md").write_text(f'---\nspace: "{sid}"\nspace_aliases: {json.dumps(aliases)}\n'
                                         f'space_description: "{desc}"\n---\n')
    (v / "MATH9100" / "MATH9100 — Ch 3 — Eigenvalues.md").write_text("# x")
    threads = ThreadStore(tmp_path / "t.sqlite")
    asked: list[str] = []
    answers: list[str] = []

    async def ask(system, prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else '{"space": "none"}'

    clock = [time.time()]
    router = SpaceRouter(SpaceRegistry(v), threads, tmp_path / "r.sqlite", embedder=BagEmbedder(), ask=ask,
                         now=lambda: clock[0])
    return router, threads, asked, answers, clock


async def test_pinned_and_alias_matches(setup) -> None:
    router, *_ = setup
    assert (await router.route("anything", "Oni")).how == "pinned"
    r = await router.route("help with my Math 9100 final", None)
    assert (r.space, r.how, r.score) == ("MATH9100", "match", 1.0)
    assert (await router.route("plan the lisbon itinerary", None)).space == "Lisbon Trip"
    assert (await router.route("hi", None)).space == NO_SPACE


async def test_note_titles_feed_the_local_match(setup) -> None:
    router, *_ = setup
    assert "MATH9100: Ch 3 — Eigenvalues" in router.topics(router.spaces.get("MATH9100"))
    assert (await router.route("ch 3 eigenvalues", None)).space == "MATH9100"


async def test_sticky_follow_ups_and_strong_switches(setup) -> None:
    router, threads, _, _, clock = setup
    s = threads.session_for("MATH9100")
    threads.append(s.id, "user", "calculus question")
    threads._conn.execute("UPDATE messages SET created_at=?", (clock[0],))
    clock[0] += 60
    r = await router.route("make it shorter", None)
    assert (r.space, r.how) == ("MATH9100", "sticky")
    assert (await router.route("now the lisbon trip", None)).space == "Lisbon Trip"  # strong: alias
    clock[0] += 11 * 60
    assert (await router.route("make it shorter", None)).how != "sticky"


async def test_learns_from_corrections_and_forgets(setup) -> None:
    router, *_ = setup
    text = "zorp the blibber flux"
    assert (await router.route(text, None)).space == NO_SPACE
    router.learn(text, "Oni", "correction")
    r = await router.route(text, None)
    assert (r.space, r.how) == ("Oni", "learned")
    [ex] = router.examples("Oni")
    assert ex.text == text and ex.source == "correction"
    router.learn(text, "Lisbon Trip", "correction")  # a later correction replaces the earlier label
    assert router.examples("Oni") == [] and (await router.route(text, None)).space == "Lisbon Trip"
    assert router.forget(router.examples("Lisbon Trip")[0].id)
    assert (await router.route(text, None)).space == NO_SPACE


async def test_archived_space_examples_stop_counting(setup) -> None:
    router, *_ = setup
    router.learn("zorp zorp", "Oni", "pinned")
    router.spaces.set_status("Oni", "archived")
    assert (await router.route("zorp zorp", None)).space == NO_SPACE


async def test_model_breaks_close_calls_and_cannot_invent_a_space(setup) -> None:
    router, _, asked, answers, _ = setup
    router.learn("budget plan alpha", "Oni", "pinned")
    router.learn("budget plan beta", "Lisbon Trip", "pinned")
    answers.append('{"space": "Lisbon Trip"}')
    r = await router.route("budget plan", None)
    assert (r.space, r.how) == ("Lisbon Trip", "model") and "Lisbon Trip" in asked[-1]
    answers.append('{"space": "Secret Space"}')
    assert (await router.route("budget plan", None)).space == NO_SPACE


async def test_suggestions_skip_short_declined_and_existing(setup) -> None:
    router, _, asked, answers, _ = setup
    assert await router.suggest("hi there") is None and asked == []
    answers.append('{"new_space": {"name": "Driving Test", "description": "Learning to drive"}}')
    long = "I want to start preparing for my driving test over the next two months"
    assert await router.suggest(long) == {"name": "Driving Test", "description": "Learning to drive"}
    router.decline("driving test")
    answers.append('{"new_space": {"name": "Driving Test", "description": "x"}}')
    assert await router.suggest(long) is None
    answers.append('{"new_space": {"name": "oni", "description": "x"}}')
    assert await router.suggest(long) is None


async def test_naming_an_archived_space_offers_reopen(setup) -> None:
    router, *_ = setup
    assert (await router.route("plans for lisbon", None)).reopen is None  # active: routes, nothing to reopen
    router.spaces.set_status("Lisbon Trip", "archived")
    r = await router.route("what did we book for the Lisbon trip?", None)
    assert r.space != "Lisbon Trip" and r.reopen == "Lisbon Trip"
    assert (await router.route("anything", "Oni")).reopen is None  # pinned messages are not second-guessed


async def test_with_no_space_yet_a_message_still_goes_through(tmp_path: Path) -> None:
    class Real(BagEmbedder):
        def encode(self, texts):
            return super().encode(texts) if texts else np.array([], dtype=np.float32)  # what sentence-transformers does

    router = SpaceRouter(SpaceRegistry(tmp_path / "empty"), ThreadStore(tmp_path / "t.sqlite"), tmp_path / "r.sqlite", embedder=Real())
    assert (await router.route("water the fern", None)).space == NO_SPACE


async def test_a_model_that_does_not_answer_cannot_hold_a_message_back(setup, monkeypatch) -> None:
    router, _, asked, _, _ = setup
    router.learn("budget plan alpha", "Oni", "pinned")
    router.learn("budget plan beta", "Lisbon Trip", "pinned")

    async def hangs(system, prompt):
        asked.append(prompt)
        await asyncio.sleep(60)

    router._ask = hangs
    monkeypatch.setattr("oni.router.ASK_TIMEOUT_S", 0.05)
    assert (await asyncio.wait_for(router.route("budget plan", None), 2)).space == NO_SPACE and len(asked) == 1
    router.model_down = lambda: True  # Claude is known to be down: do not even ask
    assert (await router.route("budget plan", None)).space == NO_SPACE and len(asked) == 1


async def test_a_guess_agrees_with_the_route_and_asks_no_model(setup) -> None:
    router, threads, asked, _, clock = setup
    for text in ("help with my Math 9100 final", "plan the lisbon itinerary", "hi", "ch 3 eigenvalues"):
        assert await router.guess(text) == (await router.route(text, None)).space
    router.scores = lambda text: {"Oni": (0.70, "match"), "Lisbon Trip": (0.69, "match")}  # a model would have to decide
    assert await router.guess("the plan") == "Oni" and asked == []
    s = threads.session_for("MATH9100")
    threads.append(s.id, "user", "calculus question")
    threads._conn.execute("UPDATE messages SET created_at=?", (clock[0],))
    assert await router.guess("make it shorter") == "MATH9100"  # a follow-up stays where it was
    assert router.examples() == []

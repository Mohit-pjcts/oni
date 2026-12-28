"""Oni is sent back to work when it gives up too early, and only then."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from oni.engine.codex import CodexEngine
from oni.engine.gate import Gate
from oni.engine.sandbox import hint
from oni.engine.second_wind import MOST, gave_up, nudge
from oni.policy import TurnState
from oni.tools.google_tools import explained
from oni.tools.stage_tools import other_way

GAVE_UP = ("I can’t close this one either, so press Command, Shift and W.", "I couldn't put the draft into WhatsApp.", "Stage is down.", "It didn't send.",
           "The video is paused now. You'll need to dismiss it yourself.", "Double-click the video and it fills the screen. Click the video once.",
           "My double-click tool can't reach the player.", "There's no way for me to do that.")
FINE = ("Done, the window is closed.", "I can't predict that.", "The PDF has 3 pages. You need to be there at 9.", "Nothing is due this week.",
        "Yes, that works. The exam starts at 18:30.", "I can't promise it stays free.", "To install it yourself later, see the README.")


@pytest.mark.parametrize("text", GAVE_UP)
def test_giving_up_is_seen(text):
    assert gave_up(text)


@pytest.mark.parametrize("text", FINE)
def test_an_ordinary_answer_is_left_alone(text):
    assert not gave_up(text) and nudge(TurnState("t"), text) is None


def test_it_names_what_was_not_tried_and_ends():
    state = TurnState("t", tried=["Bash", "mcp__oni__backstage"])
    first = nudge(state, GAVE_UP[0])
    assert first and "`backstage`:" not in first and "the shell" not in first and "`researcher`" in first and "own_code_start" in first
    assert nudge(state, GAVE_UP[0]) is None  # it looked again, tried nothing, and stands by it
    state.tried.append("Agent")
    assert MOST == 2 and nudge(state, GAVE_UP[0]) and "`researcher`:" in first
    state.tried.append("Agent")
    assert nudge(state, GAVE_UP[0]) is None


def test_not_after_his_no_his_stop_or_for_a_pin():
    for state in (TurnState("t", leave_it=True), TurnState("t", stopped=True), TurnState("t", allowlist=("search_vault",))):
        assert nudge(state, GAVE_UP[0]) is None
    assert nudge(TurnState("t", tried=["mcp__oni__iphone"]), "I can't enter your PIN.") is None


async def test_the_gate_keeps_what_was_tried_and_stops_after_an_uncertain_send():
    state = TurnState("t")

    async def emit(_event):
        return None

    gate = Gate(state, None, None, emit, SimpleNamespace(believed=lambda: None))
    await gate.after("mcp__oni__backstage_look", {}, "a window")
    assert state.tried == ["mcp__oni__backstage_look"] and not state.leave_it
    await gate.after("mcp__oni__send_message", {}, "Error: delivery unknown. Do not resend. Read the chat first.", ok=False)
    assert state.leave_it


def test_a_failure_names_the_next_way():
    assert "`backstage` on mail.google.com" in explained("gmail", "invalid_grant")
    assert "surely did not go out" in other_way("whatsapp", True) and "backstage_look" in other_way("instagram", False)
    assert "backstage" in hint("Finder got an error: A privilege violation occurred. (-10004)")


def test_a_fact_that_is_nowhere_is_an_answer_and_a_failed_screen_job_gets_a_second_go():
    looked = TurnState("t", tried=["mcp__oni__search_vault", "mcp__oni__search_emails"])
    assert nudge(looked, "I couldn't find the hotel's name.") is None
    assert nudge(TurnState("t", tried=["mcp__oni__search_vault"]), "I couldn't find the hotel's name.")
    again = nudge(TurnState("t", tried=["mcp__oni__backstage", "mcp__oni__backstage_look"]), "I couldn't close it.")
    assert again and "`backstage` once more" in again


async def test_codex_is_sent_back_to_work_in_the_same_thread():
    asked, texts = [], []

    class App:
        async def turn(self, thread, text, items, **_kw):
            asked.append((thread, text))
            texts.append("I can't close it." if len(asked) == 1 else "Closed.")
            yield "item/completed", {}

    turn = SimpleNamespace(state=TurnState("t"), request=None)
    notes = [n async for n in CodexEngine._until_done(SimpleNamespace(_model=lambda _r: None), turn, App(), "th", "close it", "medium", texts)]
    assert len(notes) == 2 and [a[0] for a in asked] == ["th", "th"] and asked[0][1] == "close it" and "`backstage`" in asked[1][1]

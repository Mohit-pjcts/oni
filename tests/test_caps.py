"""The switches for Oni's own limits: what each one lets through, and that anything unclear means "on"."""

from __future__ import annotations

import json

import pytest

from oni import caps, voice
from oni.config import get_settings
from oni.server import create_app
from oni.usage import UsageTracker

from .helpers import FakeEngine, client

ON = dict.fromkeys(caps.CAPS, True)


def used(tmp_path, five: float, week: float, status: str = "allowed") -> UsageTracker:
    tracker = UsageTracker(tmp_path / "usage.json")
    tracker.update({"status": status, "unifiedWindows": {"five_hour": {"utilization": five}, "seven_day": {"utilization": week}}})
    return tracker


@pytest.mark.parametrize("text", ["", "{", "[]", '{"runpod": "off"}', '{"runpod": 0, "claude_week": null}'])
def test_a_missing_or_strange_file_means_every_cap_is_on(tmp_path, text):
    assert caps.load(tmp_path) == ON
    (tmp_path / caps.FILE).write_text(text)
    assert caps.load(tmp_path) == ON


def test_one_switch_changes_one_cap(tmp_path):
    assert caps.switch(tmp_path, {"codex": False}) == ON | {"codex": False}
    assert caps.switch(tmp_path, {"runpod": False})["codex"] is False and caps.switch(tmp_path, {"runpod": True})["runpod"]
    with pytest.raises(ValueError, match="no such cap"):
        caps.switch(tmp_path, {"email": False})


def test_each_claude_switch_lets_background_work_through_its_own_window_only(tmp_path):
    tracker = used(tmp_path, five=0.9, week=0.95)
    caps.switch(tmp_path, {"claude_five_hour": False})
    assert tracker.should_defer_background()  # the week still holds it
    caps.switch(tmp_path, {"claude_week": False})
    assert not tracker.should_defer_background()
    assert used(tmp_path, five=1.0, week=0.95, status="rejected").should_defer_background()  # Claude's own limit is no switch


def test_talk_starts_with_the_last_credits_but_never_without_any(tmp_path):
    assert voice.floor() == 3000
    caps.switch(get_settings().data_dir, {"elevenlabs": False})
    assert voice.floor() == 1


async def test_the_cost_tab_reads_and_switches_them():
    app = create_app(engine=FakeEngine(), schedule_jobs=False)
    async with client(app) as c:
        assert (await c.put("/cost/caps", json={"claude_week": False})).json() == ON | {"claude_week": False}
        assert (await c.put("/cost/caps", json={"email": False})).status_code == 422
        assert (await c.put("/cost/caps", json={"runpod": False}, headers={"origin": "https://strange.test"})).status_code == 403
    assert json.loads((get_settings().data_dir / caps.FILE).read_text()) == ON | {"claude_week": False}

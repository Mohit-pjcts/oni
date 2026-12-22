import json
import time

from oni.usage import UsageTracker


def event(five, seven, five_resets, seven_resets, status="allowed"):
    return {"status": status, "resetsAt": five_resets, "unifiedWindows": {
        "five_hour": {"utilization": five, "resetsAt": five_resets}, "seven_day": {"utilization": seven, "resetsAt": seven_resets}}}


def test_usage_survives_a_restart(tmp_path):
    now = int(time.time())
    UsageTracker(tmp_path / "usage.json").update(event(0.8, 0.2, now + 900, now + 9000))
    again = UsageTracker(tmp_path / "usage.json")
    assert again.snapshot.current() == (0.8, 0.2) and again.should_defer_background()


def test_a_window_that_has_reset_is_not_shown_or_counted(tmp_path):
    now = int(time.time())
    tracker = UsageTracker(tmp_path / "usage.json")
    tracker.update(event(0.9, 0.3, now - 1, now + 9000))
    assert tracker.snapshot.current() == (None, 0.3) and not tracker.should_defer_background()
    tracker.update(event(0.1, 0.9, now + 900, now - 1))
    assert tracker.snapshot.current() == (0.1, None) and not tracker.should_defer_background()


def test_a_limit_reached_before_the_restart_still_holds(tmp_path):
    now = int(time.time())
    UsageTracker(tmp_path / "usage.json").update(event(1.0, 0.2, now + 900, now + 9000, "rejected"))
    assert UsageTracker(tmp_path / "usage.json").claude_blocked() == "rate_limit"


def test_a_damaged_file_is_ignored(tmp_path):
    path = tmp_path / "usage.json"
    for bad in ("{", "[]", json.dumps({"five_hour": 0.5, "unknown": 1})):
        path.write_text(bad)
        UsageTracker(path).should_defer_background()

from datetime import datetime

from oni.alerts import AlertService, parse_calendar
from oni.scheduler import HKT

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=HKT).timestamp()


def ev(title, day_time, eid, loc=""):
    start = f"Wednesday, {day_time}:00"
    return f"- {title} | {start} → x | calendar=Home | id={eid}" + (f" | location={loc}" if loc else "")


class Sender:
    def __init__(self):
        self.sent, self.ok = [], True

    def notify(self, text):
        self.sent.append(text)
        return "Notified." if self.ok else "Error: Messages not authorised"


def make(tmp_path, raw):
    box, sender = {"raw": raw}, Sender()
    svc = AlertService(notifier=sender, fetch=lambda: box["raw"], path=tmp_path / "a.sqlite")
    svc.update(enabled=True)
    return svc, box, sender


def test_parse_handles_locale_display_location_and_junk():
    items = parse_calendar(ev("Dentist", "16 December 2026 at 09:30", "e1", "Central") + "\nnonsense\nNo events found in that range.")
    assert [(i.title, i.id) for i in items] == [("Dentist", "e1")] and "@ Central" in items[0].detail
    assert items[0].when == datetime(2026, 12, 16, 9, 30, tzinfo=HKT).timestamp()


async def test_baseline_is_silent_then_new_changed_removed_each_alert_once(tmp_path):
    a = ev("Lecture", "17 December 2026 at 10:00", "e1")
    svc, box, sender = make(tmp_path, a)
    assert (await svc.check(NOW))["status"] == "baseline" and sender.sent == []
    box["raw"] = a + "\n" + ev("Dinner", "17 December 2026 at 19:00", "e2")
    assert (await svc.check(NOW))["status"] == "sent" and "New: Dinner" in sender.sent[-1]
    assert (await svc.check(NOW))["status"] == "quiet-nothing-to-say"  # same snapshot: nothing, no repeat
    box["raw"] = ev("Lecture", "17 December 2026 at 11:00", "e1") + "\n" + ev("Dinner", "17 December 2026 at 19:00", "e2")
    await svc.check(NOW)
    assert "Changed: Lecture" in sender.sent[-1] and "11:00" in sender.sent[-1]
    box["raw"] = ev("Dinner", "17 December 2026 at 19:00", "e2")
    await svc.check(NOW)
    assert "Removed: Lecture" in sender.sent[-1] and len(sender.sent) == 3


async def test_heads_up_once_and_a_past_removed_event_is_not_news(tmp_path):
    soon = ev("Standup", "15 December 2026 at 12:20", "e1")
    svc, box, sender = make(tmp_path, ev("Old", "15 December 2026 at 09:00", "e0"))
    await svc.check(NOW)  # baseline
    box["raw"] = soon  # "Old" vanished but was already over
    await svc.check(NOW)
    assert "In 20 min: Standup" in sender.sent[-1]
    assert "Removed: Old" not in "\n".join(sender.sent)
    n = len(sender.sent)
    await svc.check(NOW + 60)
    assert len(sender.sent) == n  # the heads-up is not repeated


async def test_quiet_hours_hold_then_release_and_expired_are_dropped(tmp_path):
    night = datetime(2026, 12, 16, 2, 0, tzinfo=HKT).timestamp()
    svc, box, sender = make(tmp_path, "")
    await svc.check(night)  # baseline (empty)
    box["raw"] = ev("Early flight", "16 December 2026 at 07:30", "e1") + "\n" + ev("Gone by morning", "16 December 2026 at 03:00", "e2")
    assert (await svc.check(night))["status"] == "held" and sender.sent == []
    morning = datetime(2026, 12, 16, 7, 5, tzinfo=HKT).timestamp()
    assert (await svc.check(morning))["status"] == "sent"
    assert "Early flight" in sender.sent[-1] and "Gone by morning" not in sender.sent[-1]


async def test_failed_send_is_retried_and_off_means_off(tmp_path):
    svc, box, sender = make(tmp_path, "")
    await svc.check(NOW)
    box["raw"] = ev("Thing", "17 December 2026 at 10:00", "e1")
    sender.ok = False
    assert (await svc.check(NOW))["status"] == "send-failed"
    sender.ok = True
    assert (await svc.check(NOW))["status"] == "sent"  # same alert, retried, not lost
    svc.update(enabled=False)
    assert (await svc.check(NOW))["status"] == "off"


async def test_alerts_api_roundtrip_and_write_endpoints_are_loopback_only():
    import httpx

    from oni.server import create_app

    from .test_server import FakeEngine

    app = create_app(engine=FakeEngine(), schedule_jobs=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        assert (await c.get("/alerts")).json()["settings"]["enabled"] is False  # opt-in: off by default
        assert (await c.patch("/alerts", json={"lead_minutes": 2})).status_code == 422
        assert (await c.patch("/alerts", json={"enabled": True, "lead_minutes": 15})).json()["lead_minutes"] == 15
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://100.64.0.5") as c:
        assert (await c.patch("/alerts", json={"enabled": False})).status_code == 403
        assert (await c.post("/alerts/check-now")).status_code == 403

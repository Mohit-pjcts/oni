import asyncio

import pytest

from oni.approvals import Answer, ApprovalBroker
from oni.spend import CapExceeded, Ledger
from oni.threads import ThreadStore
from oni.usage import UsageTracker, is_rate_limit_error


def test_thread_roundtrip_and_replay():
    store = ThreadStore()
    t = store.create("hello")
    store.append(t.id, "user", "what is 2+2")
    store.append(t.id, "assistant", "4", engine="claude")
    store.append(t.id, "tool", "{...}")
    store.set_session(t.id, "claude", "sess-1")
    got = store.get(t.id)
    assert got.session_id == "sess-1" and got.engine == "claude"
    replay = store.replay_prompt(t.id)
    assert "USER: what is 2+2" in replay and "ASSISTANT: 4" in replay
    assert "{...}" not in replay  # tool noise is not replayed
    store.delete(t.id)
    assert store.get(t.id) is None and store.messages(t.id) == []


def test_stores_are_usable_from_other_threads():
    """Regression (found by the live e2e run): a store built in one thread is used from the
    server's and the MCP tool workers' threads."""
    import threading

    store, ledger = ThreadStore(), Ledger()
    errors = []

    def work(i):
        try:
            t = store.create(f"t{i}")
            store.append(t.id, "user", "x")
            ledger.reserve("runpod", f"job-{i}", 1.0, 100)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert len(store.list()) == 8 and ledger.month_total("runpod") == 8.0


def test_replay_truncates_oldest_first():
    store = ThreadStore()
    t = store.create()
    for i in range(50):
        store.append(t.id, "user", f"message-{i} " + "x" * 200)
    out = store.replay_prompt(t.id, max_chars=1000)
    assert out.startswith("[earlier conversation omitted]") and "message-49" in out


def test_ledger_enforces_cap_and_is_idempotent():
    ledger = Ledger()
    assert ledger.reserve("runpod", "job-1", 12.0, cap_usd=20) is True
    assert ledger.reserve("runpod", "job-1", 12.0, cap_usd=20) is False  # retry: no double bill
    assert ledger.month_total("runpod") == 12.0
    with pytest.raises(CapExceeded):
        ledger.reserve("runpod", "job-2", 9.0, cap_usd=20)  # 12 + 9 > 20: fail closed
    ledger.settle("job-1", 3.5)
    assert ledger.remaining("runpod", 20) == 16.5
    assert ledger.reserve("runpod", "job-2", 9.0, cap_usd=20) is True


def test_ledger_release_only_drops_unsettled():
    ledger = Ledger()
    ledger.reserve("runpod", "a", 5, 20)
    ledger.reserve("runpod", "b", 5, 20)
    ledger.settle("b", 4)
    ledger.release("a")
    ledger.release("b")
    assert ledger.month_total("runpod") == 4.0


def test_usage_defers_background_at_70_percent_and_when_limited():
    u = UsageTracker()
    assert not u.should_defer_background()
    u.update({"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.18}}})
    assert not u.should_defer_background()
    u.update({"status": "allowed_warning", "unifiedWindows": {"five_hour": {"utilization": 0.72}}})
    assert u.should_defer_background()
    u.update({"status": "rejected", "unifiedWindows": {"five_hour": {"utilization": 0.1}}})
    assert u.snapshot.limited and u.should_defer_background()


def test_a_week_that_is_73_percent_used_does_not_switch_the_memory_off():
    u = UsageTracker()
    u.update({"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.2}, "seven_day": {"utilization": 0.73}}})
    assert not u.should_defer_background()
    u.update({"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.2}, "seven_day": {"utilization": 0.91}}})
    assert u.should_defer_background()


def test_rate_limit_error_detection():
    assert is_rate_limit_error("rate_limit", None)
    assert is_rate_limit_error(None, 429)
    assert not is_rate_limit_error("server_error", 500)


async def test_approval_broker_resolve_and_timeout():
    broker = ApprovalBroker(timeout_s=0.2)
    seen = []

    async def emit(event):
        seen.append(event)

    task = asyncio.create_task(broker.request("t1", "Bash", {"command": "x"}, "why", emit))
    await asyncio.sleep(0.05)
    (pending,) = broker.pending()
    assert broker.resolve(pending.id, True) is True
    assert await task is Answer.APPROVED
    assert broker.resolve(pending.id, True) is False  # already resolved

    # an unanswered approval auto-denies
    assert await broker.request("t1", "Bash", {}, "why", emit) is Answer.TIMED_OUT
    types = [e.type for e in seen]
    assert types.count("approval_request") == 2 and types.count("approval_resolved") == 2
    assert [e.data["timed_out"] for e in seen if e.type == "approval_resolved"] == [False, True]


async def test_deny_all_stops_a_threads_approvals():
    broker = ApprovalBroker(timeout_s=5)

    async def emit(event):
        pass

    task = asyncio.create_task(broker.request("t9", "Bash", {}, "why", emit))
    await asyncio.sleep(0.05)
    assert broker.deny_all("t9") == 1
    assert await task is Answer.STOPPED


def test_only_an_explicit_approve_counts_as_yes():
    assert [a for a in Answer if a] == [Answer.APPROVED]
    assert "declined" not in Answer.STOPPED.value and "did not decline" in Answer.TIMED_OUT.value

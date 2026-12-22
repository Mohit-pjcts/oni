import time

from oni.engine.base import TurnRequest
from oni.engine.failover import FailoverEngine
from oni.events import Event
from oni.threads import ThreadStore
from oni.usage import UsageTracker


async def collect(engine, request):
    return [e async for e in engine.run_turn(request)]


class Scripted:
    """An engine that replays fixed events and records what it was asked."""

    def __init__(self, name, events, store=None):
        self.name, self.events, self.store, self.requests = name, events, store, []

    async def run_turn(self, request):
        self.requests.append((request.prompt, request.user_recorded))
        if self.store and not request.user_recorded:
            self.store.append(request.thread_id, "user", request.prompt)
        for e in self.events:
            yield e

    async def stop(self, thread_id):
        return False


LIMIT = [
    Event("turn_started", {}),
    Event("error", {"kind": "rate_limit", "message": "limit", "resets_at": 123}),
    Event("result", {"is_error": True, "text": "limit"}),
]
OK = [Event("turn_started", {}), Event("text", {"text": "hi"}), Event("result", {"is_error": False, "text": "hi"})]


async def test_rate_limit_fails_over_and_holds_back_the_failed_attempt():
    store = ThreadStore()
    tid = store.create("t").id
    primary, fallback = Scripted("claude", LIMIT, store), Scripted("codex", OK, store)
    events = await collect(FailoverEngine(primary, fallback, UsageTracker()), TurnRequest(tid, "question"))
    types = [e.type for e in events]
    assert "error" not in types and types.count("result") == 1 and events[-1].data["text"] == "hi"
    switch = next(e for e in events if e.type == "engine_switch")
    assert switch.data == {"from": "claude", "to": "codex", "reason": "usage limit reached", "resets_at": 123}
    assert fallback.requests == [("question", True)]  # user message not recorded twice
    assert [m.content for m in store.messages(tid)] == ["question"]


async def test_other_errors_do_not_fail_over():
    boom = [Event("turn_started", {}), Event("error", {"kind": "engine", "message": "x"})]
    fallback = Scripted("codex", OK)
    events = await collect(FailoverEngine(Scripted("claude", boom), fallback, UsageTracker()), TurnRequest("t", "q"))
    assert events[-1].type == "error" and fallback.requests == []


async def test_a_known_active_limit_skips_the_primary():
    usage = UsageTracker()
    usage.update({"status": "rejected", "resetsAt": int(time.time()) + 3600})
    primary, fallback = Scripted("claude", OK), Scripted("codex", OK)
    events = await collect(FailoverEngine(primary, fallback, usage), TurnRequest("t", "q"))
    assert primary.requests == [] and events[0].data["reason"] == "usage limit still active"
    usage.update({"status": "rejected", "resetsAt": int(time.time()) - 5})  # window has reset: try Claude again
    await collect(FailoverEngine(primary, fallback, usage), TurnRequest("t", "q"))
    assert len(primary.requests) == 1


async def test_failed_claude_turn_leaves_no_error_text_in_the_transcript():
    """Regression: a rate-limit error's text used to be stored as an assistant message."""
    from claude_agent_sdk import AssistantMessage, TextBlock

    from .fakes import result
    from .test_engine import collect as collect_claude
    from .test_engine import make_engine

    async def script(options, client):
        yield AssistantMessage(content=[TextBlock(text="You've hit your limit")], model="m", error="rate_limit")
        yield result(text="You've hit your limit", is_error=True)

    engine, threads, _ = make_engine(script)
    t = threads.create("t")
    events = await collect_claude(engine, t.id, "do it")
    assert any(e.type == "error" and e.data["kind"] == "rate_limit" for e in events)
    assert [(m.role, m.content) for m in threads.messages(t.id)] == [("user", "do it")]

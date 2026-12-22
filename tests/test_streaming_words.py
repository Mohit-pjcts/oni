"""Words shown while they are written: live only, and always replaced by the stored text."""

from __future__ import annotations

import asyncio
import json

from claude_agent_sdk import AssistantMessage, StreamEvent, TextBlock, ToolUseBlock

from oni.engine.base import TurnRequest
from oni.events import Event
from oni.trace_store import TraceStore
from oni.turns import TurnManager

from .fakes import result
from .test_engine import collect, make_engine
from .test_stream import drain, make, vault  # noqa: F401 - vault is a fixture


def raw(event, parent=None):
    return StreamEvent(uuid="u", session_id="S1", event=event, parent_tool_use_id=parent)


def words(text, parent=None):
    return raw({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}, parent)


def block(kind, **kw):
    return raw({"type": "content_block_start", "index": 0, "content_block": {"type": kind, **kw}})


async def test_the_engine_emits_words_then_the_whole_block():
    async def script(options, client):
        assert options.include_partial_messages is True
        yield raw({"type": "message_start", "message": {}})
        yield block("thinking")
        yield block("tool_use", name="mcp__oni__search_vault")
        yield raw({"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": "{"}})
        yield words("not for him", parent="researcher-call")
        yield words("It is ")
        yield words("due Friday.")
        yield AssistantMessage(content=[TextBlock(text="It is due Friday.")], model="m")
        yield result(text="It is due Friday.")

    engine, threads, _ = make_engine(script)
    t = threads.create()
    events = await collect(engine, t.id)
    assert [(e.type, e.data) for e in events[1:-1]] == [
        ("doing", {"what": "thinking", "tool": None}),
        ("doing", {"what": "tool", "tool": "mcp__oni__search_vault"}),
        ("text_delta", {"text": "It is ", "agent": None}),
        ("text_delta", {"text": "due Friday.", "agent": None}),
        ("text", {"text": "It is due Friday.", "agent": None}),
    ]
    assert [m.content for m in threads.messages(t.id)] == ["hi", "It is due Friday."]


async def test_nobody_watches_a_background_job_write():
    seen = []

    async def script(options, client):
        seen.append(options.include_partial_messages)
        yield result()

    engine, threads, _ = make_engine(script)
    await collect(engine, threads.create(kind="brief").id, background=True)
    assert seen == [False]


class Writer:
    """An engine that writes a reply in pieces and stops halfway until told to go on."""

    name = "fake"

    def __init__(self) -> None:
        self.go = asyncio.Event()

    async def run_turn(self, request):
        yield Event("turn_started", {})
        await asyncio.sleep(0)  # the client that started the turn attaches
        yield Event("text_delta", {"text": "Hel", "agent": None})
        await self.go.wait()
        yield Event("text_delta", {"text": "lo", "agent": None})
        yield Event("text", {"text": "Hello", "agent": None})
        yield Event("tool_use", {"id": "1", "name": "Bash", "input": {}, "agent": None})
        yield Event("result", {"text": "Hello", "is_error": False})

    async def stop(self, thread_id):
        return False


async def test_a_client_that_attaches_late_replays_only_what_is_stored():
    from oni.engine.base import TurnRequest

    engine, trace = Writer(), TraceStore()
    turns = TurnManager(engine, trace)
    run = turns.start(TurnRequest("t", "hi", turn_id="turn1"))
    early = asyncio.create_task(_types(run.stream()))
    await asyncio.sleep(0.02)
    late = asyncio.create_task(_types(run.stream(1)))  # it has seen one stored event: the index does not count words
    await asyncio.sleep(0.02)
    engine.go.set()
    assert await early == ["turn_started", "text_delta", "text_delta", "text", "tool_use", "result"]
    assert await late == ["text_delta", "text", "tool_use", "result"]
    assert await _types(run.stream()) == ["turn_started", "text", "tool_use", "result"]
    await run.task
    assert [s["type"] for s in trace.turn("turn1")["steps"]] == ["prompt", "turn_started", "text", "tool_use", "result"]
    assert run._followers == []


async def _types(events):
    return [e.type async for e in events]


async def test_the_stream_publishes_words_as_live_only_deltas(vault):  # noqa: F811
    stream, engine, threads = make(vault)

    async def run_turn(request):
        yield Event("doing", {"what": "thinking", "tool": None})
        yield Event("text_delta", {"text": "Hel", "agent": None})
        yield Event("text", {"text": "Hello", "agent": None})
        yield Event("result", {"text": "Hello", "is_error": False})

    engine.run_turn = run_turn
    stream.start()
    q = stream.watch()
    receipt = await stream.submit("MATH2014: hello")
    await drain(stream)
    await asyncio.sleep(0.02)
    seen = [q.get_nowait() for _ in range(q.qsize())]
    turn = [e for e in seen if e["type"].startswith("turn.")]
    assert [e["type"] for e in turn] == ["turn.doing", "turn.delta", "turn.text", "turn.result"]
    delta = turn[1]
    assert delta["data"] == {"text": "Hel"} and delta["message_id"] == receipt["message_id"] and delta["space"] == "MATH2014"
    assert set(delta) == set(turn[2])  # the same fields as its siblings
    assert "Hel\"" not in json.dumps([m["content"] for m in threads.stream()])
    await stream.close()


async def test_words_never_push_stored_events_out_of_a_slow_dashboard(vault):  # noqa: F811
    stream, _, _ = make(vault)
    q = stream.watch()
    for _ in range(q.room * 2):
        stream.publish("turn.delta", "MATH2014", {"text": "x"}, 1)
    assert q.qsize() <= q.room // 2 + 1
    stream.publish("turn.approval_request", "MATH2014", {"id": "a"}, 1)
    assert [q.get_nowait() for _ in range(q.qsize())][-1]["type"] == "turn.approval_request"


async def test_a_tool_call_without_words_shows_what_oni_is_doing():
    async def script(options, client):
        yield raw({"type": "message_start", "message": {}})
        yield block("tool_use", name="Bash")
        yield AssistantMessage(content=[ToolUseBlock(id="1", name="Bash", input={})], model="m")
        yield raw({"type": "message_start", "message": {}})
        yield result()

    engine, threads, _ = make_engine(script)
    events = await collect(engine, threads.create().id)
    assert [e.data["what"] for e in events if e.type == "doing"] == ["thinking", "tool", "thinking"]


async def test_a_stalled_watcher_never_loses_a_card():
    """However many words and tool calls come first, the card and its answer arrive, and in the right order."""
    class Bursts:
        name = "burst"

        async def run_turn(self, request):
            for n in range(3000):
                yield Event("text_delta", {"text": "w "})
                yield Event("tool_use", {"id": str(n), "name": "Read", "input": {}})
            yield Event("approval_request", {"id": "card", "tool": "x", "input": {}})
            for n in range(3000):
                yield Event("tool_result", {"id": str(n), "ok": True, "preview": ""})
            yield Event("approval_resolved", {"id": "card", "approved": True})
            yield Event("result", {"text": "ok"})

    turns = TurnManager(Bursts())
    watcher = turns.watch()
    async for _ in turns.start(TurnRequest("t", "x")).stream():
        pass
    seen = [watcher.get_nowait()[1].type for _ in range(watcher.qsize())]
    assert [t for t in seen if t in ("approval_request", "approval_resolved", "result")] == ["approval_request", "approval_resolved", "result"]
    assert len(seen) == watcher.room and "text_delta" not in seen[600:]


async def test_a_full_stream_watcher_still_gets_the_card(vault):  # noqa: F811
    stream, _, _ = make(vault)
    watcher = stream.watch()
    for n in range(watcher.room * 2):
        stream.publish("turn.tool_use", "Oni", {"n": n})
    stream.publish("job_approval", None, {"id": "card"})
    stream.publish("turn.approval_request", "Oni", {"id": "card2"})
    seen = [watcher.get_nowait() for _ in range(watcher.qsize())]
    assert [e["type"] for e in seen[-2:]] == ["job_approval", "turn.approval_request"] and len(seen) == watcher.room
    assert seen[0]["data"] == {"n": 2}  # the oldest news made room


async def test_a_trace_that_cannot_be_written_does_not_end_a_turn():
    class Broken:
        def record_prompt(self, *a):
            raise OSError("disk full")

        record = record_prompt

    class Answers:
        name = "answers"

        async def run_turn(self, request):
            yield Event("result", {"text": "ok"})

    run = TurnManager(Answers(), Broken()).start(TurnRequest("t", "x"))
    await run.task
    assert run.outcome() == ("done", "")

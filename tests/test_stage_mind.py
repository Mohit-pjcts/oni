"""What Stage asks Oni: quick because processes are kept, and clean because they are wiped in between."""

import asyncio
import json

import pytest
from claude_agent_sdk import AssistantMessage, TextBlock
from fastapi import FastAPI

from oni.config import get_settings
from oni.outage import RATE_LIMIT
from oni.stage_mind import CAREFUL, CLEAR, QUICK, Failed, Question, StageMind, build_mind_router
from oni.usage import UsageTracker
from tests.fake_codex import FakeCodex
from tests.fakes import FakeClient, factory, result
from tests.helpers import client

SCHEMA = {"type": "object", "properties": {"status": {"type": "string"}}, "required": ["status"]}


def question(user="GOAL: one", **more):
    return Question(system="You press buttons.", user=user, answer=SCHEMA, **more)


def says(*answers, clear_fails=False, error=None):
    """A Claude that gives these answers in turn, and then its last one again."""
    left = list(answers)

    async def script(options, fake):
        if fake.prompt == CLEAR:
            yield result(is_error=clear_fails)
            return
        text = left.pop(0) if len(left) > 1 else left[0]
        yield AssistantMessage(content=[TextBlock(text=text)], model="m", error=error)
        yield result(text=text, is_error=error is not None)
    return script


@pytest.fixture
def mind():
    minds = []

    def make(script, codex=None):
        FakeClient.started.clear()
        usage = UsageTracker()
        usage.stand_in = codex is not None
        minds.append(StageMind(get_settings(), usage, client=factory(script), launch=codex.launch if codex else None))
        return minds[-1]
    return make


async def test_a_process_is_wiped_and_used_again(mind):
    m = mind(says('{"status":"done"}'))
    first = await m.ask(question("GOAL: one"))
    await m.settled()
    await m.ask(question("GOAL: two"))
    await m.settled()
    assert first["answer"] == {"status": "done"} and first["model"] == QUICK
    [process] = FakeClient.started
    assert process.prompts == ["GOAL: one", CLEAR, "GOAL: two", CLEAR]
    options = process.options
    assert options.tools == [] and options.mcp_servers == {} and options.setting_sources == []
    assert "no-session-persistence" in options.extra_args  # what is on the screen is not written to a transcript
    assert options.env["ANTHROPIC_API_KEY"] == ""
    await m.close()
    assert process.closed


async def test_a_process_that_could_not_be_wiped_is_ended(mind):
    m = mind(says('{"status":"done"}', clear_fails=True))
    await m.ask(question())
    await m.settled()
    assert FakeClient.started[0].closed
    await m.ask(question())
    assert len(FakeClient.started) == 2
    await m.close()


async def test_the_answer_is_handed_over_before_the_process_is_finished(mind):
    finish = asyncio.Event()

    async def script(options, fake):
        if fake.prompt != CLEAR:
            yield AssistantMessage(content=[TextBlock(text='{"status":"done"}')], model="m")
            await finish.wait()
        yield result()
    m = mind(script)
    assert (await asyncio.wait_for(m.ask(question("one")), 2))["answer"] == {"status": "done"}
    second = asyncio.create_task(m.ask(question("two")))  # waits for the one that is about to be wiped, and starts no other
    await asyncio.sleep(0.05)
    finish.set()
    await second
    await m.settled()
    [process] = FakeClient.started
    assert process.prompts == ["one", CLEAR, "two", CLEAR]
    assert json.loads(process.options.env["CLAUDE_CODE_EXTRA_BODY"]) == {"thinking": {"type": "disabled"}}
    await m.close()


async def test_other_instructions_get_another_process(mind):
    m = mind(says('{"status":"done"}'))
    await m.ask(question())
    await m.settled()
    careful = await m.ask(question(careful=True, effort="high"))
    assert careful["model"] == CAREFUL
    assert [c.options.effort for c in FakeClient.started] == [None, "high"]
    await m.close()


async def test_a_talk_has_a_process_of_its_own_until_it_ends(mind):
    m = mind(says('{"status":"go"}'))
    await m.ask(question("look", talk="a", first=True))
    await m.ask(question("GOAL: other"))
    await m.ask(question("look again", talk="a"))
    await m.settled()
    talk, other = FakeClient.started
    assert talk.prompts == ["look", "look again"] and other.prompts == ["GOAL: other", CLEAR]
    m.end_talk("a")
    await m.settled()
    assert talk.closed
    with pytest.raises(Failed, match="no longer has"):
        await m.ask(question("and now?", talk="a"))
    await m.close()


async def test_an_unusable_answer_is_asked_for_once_more(mind):
    m = mind(says("Sure! I would press it.", '{"status":"done"}'))
    assert (await m.ask(question()))["answer"] == {"status": "done"}
    await m.close()
    m = mind(says('{"other":1}'))
    with pytest.raises(Failed, match="twice"):
        await m.ask(question())
    await m.close()


async def test_getting_ready_happens_once(mind):
    m = mind(says("{}"))
    assert await m.ready(question()) is True
    await m.settled()
    assert await m.ready(question()) is False
    assert len(FakeClient.started) == 1
    await m.close()


async def test_codex_answers_while_claude_is_at_its_limit(mind):
    async def script(session):
        session.say('{"status":"done"}')
    codex = FakeCodex(script)
    m = mind(says("limit reached", error="rate_limit"), codex)
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}
    got = await m.ask(question([{"type": "text", "text": "what is this?"}, picture]))
    assert got["answer"] == {"status": "done"} and got["model"] == "gpt-test"
    sent = codex.sessions[0].turn["input"]
    assert [p["type"] for p in sent] == ["text", "image"] and sent[1]["url"] == "data:image/png;base64,QUJD"
    await m.close()


async def test_without_codex_the_limit_is_said(mind):
    m = mind(says("limit reached", error="rate_limit"))
    with pytest.raises(Failed) as failed:
        await m.ask(question())
    assert failed.value.kind == RATE_LIMIT
    await m.close()


async def test_the_route_is_for_this_mac_and_failures_are_data(mind):
    m = mind(says("nonsense"))
    app = FastAPI()
    app.include_router(build_mind_router(m))
    body = json.loads(question().model_dump_json())
    async with client(app) as http:
        failed = await http.post("/stage/ask", json=body)
        assert failed.status_code == 503 and failed.json()["kind"] == "engine"
        assert (await http.post("/stage/ask", json=body, headers={"host": "mac.tailnet.ts.net"})).status_code == 403
    await m.close()

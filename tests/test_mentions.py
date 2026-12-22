import asyncio
import json

import pytest

from oni import mentions, quick
from oni.mentions import Mentions
from oni.tools.stage_tools import StageUnavailable
from oni.usage import UsageTracker

from .helpers import call
from .test_stage_tools import FakeStage, server_with

LIST, READ, SEND = (("POST", path) for path in ("/api/chats", "/api/chat/read", "/api/chat/send"))


def line(key, text, mine=False):
    return {"id": key, "sender": "someone", "text": text, "fromMe": mine}


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    chat = {"id": "a", "name": "sample", "preview": "old", "unread": False}
    account = {"ok": True, "account": "sample.bot"}
    stage = FakeStage({LIST: {**account, "chats": [chat]}, READ: {**account, "chat": chat, "messages": []},
                       SEND: {"ok": True, "sent": True}})
    writes = []

    async def writer(system, prompt, **kwargs):
        assert kwargs["kind"] == "mentions"
        writes.append(json.loads(prompt))
        return quick.Answer(text="test reply")

    monkeypatch.setattr(quick, "call", writer)
    return Mentions(tmp_path / "m.sqlite", "sample.bot", UsageTracker(), stage), stage, chat, writes


async def test_only_new_exact_incoming_mentions_across_restarts(inbox, tmp_path):
    job, stage, row, writes = inbox
    await job.tick()
    await job.tick()
    assert [c[1] for c in stage.calls] == [LIST[1], LIST[1]]
    row["preview"] = "latest"
    stage.replies[READ]["messages"] = [
        line("past", "@sample.bot"), line("anchor", "old"), line("1", "@sample.bot!"), line("2", "@SAMPLE.BOT."),
        line("3", "@sample.bot", True), line("4", "@sample.bot", None), line("5", "a@sample.bot"),
        line("6", "@sample.bot.extra"), line("7", "@sample.bot1"), line("8", "@sampleXbot"), line("9", "latest"),
    ]
    await job.tick()
    job = Mentions(tmp_path / "m.sqlite", "sample.bot", UsageTracker(), stage)
    await job.tick()
    row["preview"] = "changed"
    await job.tick()
    assert len(writes) == 2
    assert all(set(m) == {"from", "text"} for m in writes[0])
    sends = [c[2] for c in stage.calls if c[1] == SEND[1]]
    assert len(sends) == len({c["clientRunId"] for c in sends}) == 2
    assert all(c["id"] == "a" and c["account"] == "sample.bot" for c in sends)
    assert job.summary()["recent"][0]["status"] == "sent"


async def test_wrong_account_unavailable_and_high_usage(inbox):
    job, stage, row, writes = inbox
    job.usage.snapshot.five_hour = .70
    await job.tick()
    assert not stage.calls
    job.usage.snapshot.five_hour = .3
    await job.tick()
    row["preview"] = "@sample.bot"
    stage.replies[READ]["account"] = "other"
    stage.replies[READ]["messages"] = [line("1", row["preview"])]
    await job.tick()
    stage.replies[LIST]["account"] = "other"
    await job.tick()
    assert not writes and len(stage.calls) == 4
    stage.replies[LIST] = StageUnavailable("offline")
    await job.tick()
    assert "unavailable" in job.summary()["status"]


async def test_switch_while_writing_cancels_delivery(inbox, monkeypatch):
    job, stage, row, _writes = inbox
    await job.tick()
    row["preview"] = "@sample.bot"
    stage.replies[READ]["messages"] = [line("1", row["preview"])]

    async def cancel(*args, **kwargs):
        job.switch(False)
        return quick.Answer(text="no")

    monkeypatch.setattr(quick, "call", cancel)
    await job.tick()
    await job.tick()
    assert job.summary()["recent"][0]["status"] == "skipped"
    assert len(stage.calls) == 3
    job.switch(True)
    await job.tick()
    assert len(stage.calls) == 4


@pytest.mark.parametrize("result", [StageUnavailable("timeout"), {"sent": "unknown", "ok": False}])
async def test_unknown_is_never_retried(inbox, result):
    job, stage, row, writes = inbox
    await job.tick()
    row["preview"] = "@sample.bot"
    stage.replies[READ]["messages"] = [line("1", row["preview"])]
    stage.replies[SEND] = result
    await asyncio.gather(job.tick(), job.tick())
    await job.tick()
    assert len(writes) == 1
    assert sum(c[1] == SEND[1] for c in stage.calls) == 1
    assert job.summary()["recent"][0]["status"] == "unknown"


def test_limits_are_atomic_and_count_unknowns(inbox, monkeypatch):
    job, *_ = inbox
    monkeypatch.setattr(mentions, "PER_CHAT", 1)
    monkeypatch.setattr(mentions, "PER_DAY", 2)
    assert job._claim("1", "a")
    assert not job._claim("2", "a")
    assert job._claim("3", "b")
    assert not job._claim("4", "c")


async def test_chat_tools_pass_only_provided_identifiers(tmp_path, monkeypatch, inbox):
    _, stage, *_ = inbox
    server = await server_with(tmp_path, monkeypatch, stage)
    assert "preview" in await call(server, "list_chats", app="instagram")
    assert "messages" in await call(server, "read_chat", app="instagram", chat="sample")
    assert stage.calls[-1][2] == {"app": "instagram", "chat": "sample", "limit": 12}
    stage.replies[SEND] = {"ok": False, "sent": "unknown"}
    result = await call(server, "send_message", app="whatsapp", chat="sample", text="Hello", client_run_id="unique")
    assert result.startswith("Error: delivery unknown")
    assert stage.calls[-1][2] == {"app": "whatsapp", "chat": "sample", "text": "Hello", "clientRunId": "unique"}


async def test_writer_has_no_tools_or_settings(tmp_path, monkeypatch):
    async def fake_query(prompt, options):
        assert options.model == "haiku" and options.max_turns == 1
        assert not options.tools and not options.allowed_tools and not options.setting_sources
        assert not options.mcp_servers and options.strict_mcp_config
        assert not options.env["ANTHROPIC_API_KEY"] and not options.env["ANTHROPIC_AUTH_TOKEN"]
        assert "no-session-persistence" in options.extra_args
        for item in []:
            yield item

    monkeypatch.setattr(quick, "query", fake_query)
    answer = await quick.call("system", "question", kind="mentions")
    assert answer.failure and answer.failure[0] == quick.ENGINE
    assert "without an answer" in answer.failure[1]

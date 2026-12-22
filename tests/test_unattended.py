"""What runs while nobody is watching must end truthfully: nothing is called done that was not done, and nothing that may
have acted runs again. Real engines, Stream and runners over scripted clients."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

import pytest
from claude_agent_sdk import AssistantMessage, TextBlock, ToolPermissionContext, ToolUseBlock

from oni.approvals import ApprovalBroker
from oni.automations import AutomationRunner, AutomationStore
from oni.config import get_settings
from oni.engine.claude import ClaudeEngine
from oni.engine.codex import CodexEngine
from oni.engine.failover import FailoverEngine
from oni.jobs import run_job
from oni.outage import OutageMonitor
from oni.scheduled_tasks import TaskRunner, TaskStore
from oni.scheduler import HKT
from oni.spaces import SpaceRegistry
from oni.stream import SpaceStream
from oni.threads import ThreadStore
from oni.trace_store import TraceStore
from oni.turns import TurnManager
from oni.usage import UsageTracker

from .fakes import factory, result
from .test_outage import Phone, login_failure
from .test_restart import Engine, until

SEND = "mcp__oni__send_imessage"
TEXT = {"recipient": "+85200000000", "message": "hi"}


class Rig:
    """One server process's worth of everything, over the shared database files."""

    def __init__(self, engine=None, phone: Phone | None = None, outage: OutageMonitor | None = None, clock=time.time) -> None:
        self.phone, self.threads, self.usage = phone or Phone(), ThreadStore(), UsageTracker()
        self.usage.outage = outage
        self.engine = (engine or (lambda threads, usage: Engine(threads)))(self.threads, self.usage)
        self.turns = TurnManager(self.engine, TraceStore())
        self.stream = SpaceStream(self.threads, self.turns, SpaceRegistry(get_settings().vault_dir), self.usage, get_settings(),
                                  notifier=self.phone)
        self.tasks = TaskStore()
        self.runner = TaskRunner(self.tasks, self.stream, self.phone, outage, clock)
        self.automations = AutomationStore()
        self.automation_runner = AutomationRunner(self.automations, self.threads, self.turns, self.usage, self.phone)

    async def fire(self, prompt: str = "text Sam", repeat: str = ""):
        now = time.time()
        task = self.tasks.add(prompt, datetime.fromtimestamp(now + 60, HKT), repeat=repeat, now=now)
        assert await self.runner.run_due(datetime.fromtimestamp(now + 61, HKT)) == [task.id]
        return task

    async def ended(self, task):
        await until(lambda: self.tasks.get(task.id).status != "running")
        await asyncio.sleep(0.05)  # the message goes out in a worker thread
        return self.tasks.get(task.id)

    async def close(self) -> None:
        await self.runner.close()
        await self.stream.close()
        await self.turns.shutdown()

    async def recover(self) -> None:
        await self.stream.recover()
        self.runner.recover()
        self.automation_runner.recover()
        await self.runner.run_due()
        await self.automation_runner.run_due()


def sends(broker: ApprovalBroker, *messages: str):
    """A Claude engine that tries to send each message, one after another, and then ends its turn normally."""
    async def script(options, client):
        for n, message in enumerate(messages):
            call = TEXT | {"message": message}
            yield AssistantMessage(content=[ToolUseBlock(id=str(n), name=SEND, input=call)], model="m")
            await options.can_use_tool(SEND, call, ToolPermissionContext())
        yield AssistantMessage(content=[TextBlock(text="That is all I could do.")], model="m")
        yield result(text="That is all I could do.")

    return lambda threads, usage: ClaudeEngine(threads, broker, usage, client_factory=factory(script))


async def answer(broker: ApprovalBroker, *approved: bool) -> None:
    for yes in approved:
        await until(broker.pending)
        broker.resolve(broker.pending()[0].id, yes)
        await asyncio.sleep(0.02)


# ---- approvals nobody gave --------------------------------------------------------------------------------


async def test_a_scheduled_send_nobody_approved_is_failed_and_told() -> None:
    rig = Rig(sends(ApprovalBroker(timeout_s=0.05), "hi"))
    got = await rig.ended(await rig.fire())
    assert got.status == "failed" and "send_imessage" in got.note and "approv" in got.note
    assert "already called" not in got.note  # it was held back, so it never ran
    assert len(rig.phone.sent) == 1 and "send_imessage" in rig.phone.sent[0]


async def test_a_repeating_send_nobody_approved_does_not_show_as_done() -> None:
    rig = Rig(sends(ApprovalBroker(timeout_s=0.05), "hi"))
    got = await rig.ended(await rig.fire(repeat="daily"))
    assert (got.status, got.last_status) == ("pending", "failed")


async def test_a_send_mohit_declined_is_recorded_without_a_message() -> None:
    broker = ApprovalBroker()
    rig = Rig(sends(broker, "hi"))
    task = await rig.fire()
    await answer(broker, False)
    got = await rig.ended(task)
    assert got.status == "cancelled" and "declined: send_imessage" in got.note and rig.phone.sent == []


async def test_declining_one_wording_and_approving_the_next_is_done() -> None:
    broker = ApprovalBroker()
    rig = Rig(sends(broker, "yo", "Good morning"))
    task = await rig.fire()
    await answer(broker, False, True)
    assert (await rig.ended(task)).status == "done" and rig.phone.sent == []


async def test_an_approved_send_is_done() -> None:
    broker = ApprovalBroker()
    rig = Rig(sends(broker, "hi"))
    task = await rig.fire()
    await answer(broker, True)
    assert (await rig.ended(task)).status == "done"


async def test_an_automation_whose_send_nobody_approved_is_an_error() -> None:
    rig = Rig(sends(ApprovalBroker(timeout_s=0.05), "hi"))
    a = rig.automations.create("Ping", "text Sam")  # nothing pre-approved
    r = await rig.automation_runner.run(a)
    assert r.status == "error" and "send_imessage" in r.error and rig.automations.runs(a.id)[0]["status"] == "error"
    assert len(rig.phone.sent) == 1 and "failed" in rig.phone.sent[0]


# ---- Codex standing in for Claude ---------------------------------------------------------------------------


@pytest.mark.parametrize("events", [
    [],
    [{"type": "item.completed", "item": {"type": "agent_message", "text": "I'll look that up."}},
     {"type": "error", "message": "codex timed out after 900s"}],
])
async def test_a_codex_run_that_died_is_a_failed_task(events) -> None:
    async def codex(args, cwd, thread_id):
        for e in events:
            yield e

    def engine(threads, usage):
        usage.update({"status": "rejected", "resetsAt": int(time.time()) + 3600})
        claude = ClaudeEngine(threads, ApprovalBroker(), usage, client_factory=factory(login_failure))
        return FailoverEngine(claude, CodexEngine(threads, runner=codex), usage)

    rig = Rig(engine)
    got = await rig.ended(await rig.fire("look up the ferry"))
    assert got.status == "failed" and "codex" in got.note and len(rig.phone.sent) == 1


# ---- outages --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("fixed_at", [80, 103])  # minutes: before the task is due, and while it is being held
async def test_a_task_due_after_the_login_was_fixed_runs(fixed_at) -> None:
    now = [time.time()]
    start, probes = now[0], []

    async def probe():
        probes.append(now[0])
        return None if now[0] >= start + fixed_at * 60 else ("login", "expired")

    phone = Phone()
    outage = OutageMonitor(phone, probe, clock=lambda: now[0])
    rig = Rig(phone=phone, outage=outage, clock=lambda: now[0])
    outage.failed("login", "expired")
    task = rig.tasks.add("water plants", datetime.fromtimestamp(start + 100 * 60, HKT), now=start)
    while now[0] < start + 115 * 60:
        await outage.tick()
        await rig.runner.run_due()
        await asyncio.sleep(0)
        now[0] += 30
    assert (await rig.ended(task)).status == "done" and not any("Missed" in t for t in phone.sent)
    assert len([p for p in probes if p >= start + 100 * 60]) <= 4  # brought forward, not a probe on every tick


# ---- restarts ---------------------------------------------------------------------------------------------------


async def test_a_task_that_finished_before_the_restart_is_done() -> None:
    class SlowToClose(Engine):
        async def run_turn(self, request):
            async for event in super().run_turn(request):
                yield event
            await asyncio.sleep(30)  # the CLI is still closing when the server goes down

    rig = Rig(lambda threads, usage: SlowToClose(threads))
    task = await rig.fire("water plants")
    await until(lambda: [m for m in rig.threads.stream() if m["state"] == "done"])
    await rig.close()
    assert rig.tasks.get(task.id).status == "running"
    again = Rig()
    await again.recover()
    assert (await again.ended(task)).status == "done" and again.phone.sent == [] and again.engine.requests == []


async def test_an_unapproved_send_is_still_failed_when_a_restart_follows() -> None:
    rig = Rig(sends(ApprovalBroker(timeout_s=0.05), "hi"))
    rig.stream._maybe_rollover = lambda *a: time.sleep(0)
    task = await rig.fire()
    rig.runner._record = lambda *a: None  # the server dies before the runner hears about it
    await until(lambda: [m for m in rig.threads.stream() if m["state"] == "done"])
    await rig.close()
    again = Rig()
    await again.recover()
    got = await again.ended(task)
    assert got.status == "failed" and "send_imessage" in got.note and len(again.phone.sent) == 1


async def test_a_task_cut_off_by_a_restart_names_the_tools_it_had_called() -> None:
    rig = Rig()
    task = await rig.fire("hang: text Sam")
    await until(lambda: rig.engine.release)
    await rig.close()
    again = Rig()
    await again.recover()
    got = await again.ended(task)
    assert got.status == "failed" and "restarted" in got.note and "send_imessage" in got.note
    assert again.engine.requests == [] and len(again.phone.sent) == 1


async def test_a_task_stopped_after_it_acted_says_so() -> None:
    rig = Rig()
    task = await rig.fire("hang: text Sam")
    await until(lambda: rig.engine.release)
    await rig.stream.stop("none")
    got = await rig.ended(task)
    assert got.status == "cancelled" and "stopped" in got.note and "send_imessage" in got.note and rig.phone.sent == []


async def cut_off_automation(rig: Rig):
    a = rig.automations.create("Morning text", "hang: text Sam", 0, [{"tool": "send_imessage", "recipients": ["+85200000000"]}])
    ticker = asyncio.create_task(rig.automation_runner.run_due())
    await until(lambda: rig.engine.release)
    ticker.cancel()
    await asyncio.gather(ticker, return_exceptions=True)
    await rig.close()
    return a


async def test_an_automation_cut_off_by_a_restart_is_interrupted_told_and_not_repeated() -> None:
    a = await cut_off_automation(Rig())
    again = Rig()
    await again.recover()
    [run] = again.automations.runs(a.id)
    assert run["status"] == "interrupted" and "send_imessage" in run["summary"] and run["thread_id"]
    assert {c["tool"] for c in run["tool_calls"]} == {"send_imessage", "search_vault"}
    assert again.engine.requests == []  # the send was pre-approved: a second run would have repeated it with no click
    assert len(again.phone.sent) == 1 and "Morning text" in again.phone.sent[0] and "send_imessage" in again.phone.sent[0]
    third = Rig()
    await third.recover()
    assert third.phone.sent == [] and third.engine.requests == []


async def test_an_interrupted_automation_runs_again_the_next_day() -> None:
    a = await cut_off_automation(Rig())
    again = Rig()
    await again.recover()
    now = datetime.now(HKT)
    assert again.automations.due(now) == []
    assert [x.id for x in again.automations.due(datetime.fromtimestamp(now.timestamp() + 86400, HKT))] == [a.id]


async def test_pressing_run_while_it_is_due_does_not_start_a_second_copy() -> None:
    rig = Rig()
    a = rig.automations.create("Ping", "hang", 0)
    by_hand = asyncio.create_task(rig.automation_runner.run(a, force=True))
    await until(lambda: rig.engine.release)
    assert await rig.automation_runner.run_due() == []
    second = await rig.automation_runner.run(a, force=True)
    assert second.status != "done" and "already running" in second.error and len(rig.engine.requests) == 1
    for gate in rig.engine.release.values():
        gate.set()
    await by_hand
    assert len(rig.automations.runs(a.id)) == 1


async def test_a_crash_inside_oni_does_not_leave_an_automation_running(monkeypatch) -> None:
    rig = Rig()
    a = rig.automations.create("Ping", "x", 0)
    monkeypatch.setattr(rig.threads, "create", lambda *args, **kw: 1 / 0)
    r = await rig.automation_runner.run(a)
    assert r.status == "error" and rig.automations.runs(a.id)[0]["status"] == "error" and len(rig.phone.sent) == 1


async def test_a_job_reports_its_thread_before_the_turn_begins() -> None:
    rig, seen = Rig(), []
    r = await run_job(rig.threads, rig.turns, rig.usage, kind="automation", title="x", prompt="fine",
                      on_start=lambda thread_id: seen.append((thread_id, len(rig.engine.requests))))
    assert seen == [(r.thread_id, 0)]

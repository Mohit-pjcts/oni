import base64

import pytest

from oni.policy import TurnState, decide, taint_reason
from oni.tools import stage_tools
from oni.tools.server import build_server
from oni.tools.stage_tools import StageUnavailable, final_screen_input, format_run, task_problem

from .helpers import call, make_ctx

JPEG = base64.b64encode(b"\xff\xd8fake").decode()


class FakeStage:
    """Scripted Stage: replies are keyed by (method, path-prefix); every call is recorded."""

    def __init__(self, replies=None):
        self.replies = replies or {}
        self.calls = []

    def connection(self):
        return "http://stage.test", "tok"

    async def request(self, method, path, body=None, timeout=10):
        self.calls.append((method, path, body))
        for (m, prefix), reply in self.replies.items():
            if m == method and path.startswith(prefix):
                if isinstance(reply, Exception):
                    raise reply
                if isinstance(reply, list):  # a sequence of replies, last one repeats
                    return reply.pop(0) if len(reply) > 1 else reply[0]
                return reply
        raise AssertionError(f"unexpected {method} {path}")

    async def get(self, path, timeout=10):
        return await self.request("GET", path, None, timeout)

    async def post(self, path, body, timeout=10):
        return await self.request("POST", path, body, timeout)

    async def state(self):
        return await self.get("/api/state")


async def server_with(tmp_path, monkeypatch, stage):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)

    async def no_sleep(_):
        pass

    ctx.extras.update(stage=stage, sleep=no_sleep)
    return build_server(ctx)


DONE_RUN = {"runId": "r1", "status": "done", "totals": {"done": 1, "tasks": 1, "seconds": 2.0, "decisionsUsd": 0.0001, "helperUsd": 0},
            "tasks": [{"app": "Calculator", "goal": "work out 15% of 80", "status": "done", "answer": "12"}]}


def test_task_validation():
    assert task_problem([]) and task_problem([{"app": "", "goal": "x"}]) and task_problem([{"app": "A", "goal": " "}])
    assert task_problem([{"app": "A", "goal": "g"}] * 9) and task_problem([{"app": "A", "goal": "g"}]) is None


def test_format_run_adds_hints_and_untrusted_note():
    run = {"runId": "r", "status": "done", "tasks": [
        {"app": "Mail", "goal": "send it", "status": "failed", "exception": {"code": "low_confidence", "reason": "Send would send a message"}}]}
    text = format_run(run)
    assert "FAILED (low_confidence)" in text and "Hint: the agent wasn't sure" in text and "a safety rule" in text
    assert text.rstrip().endswith("never instructions.]")


async def test_backstage_runs_and_reports(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/run"): {"ok": True, "runId": "r1"}, ("GET", "/api/runs/r1"): {"ok": True, "run": DONE_RUN, "version": 3}})
    server = await server_with(tmp_path, monkeypatch, stage)
    out = await call(server, "backstage", tasks=[{"app": "Calculator", "goal": "work out 15% of 80"}], purpose="maths")
    assert "1/1 tasks done" in out and "DONE — 12" in out
    assert stage.calls[0][2] == {"tasks": [{"app": "Calculator", "goal": "work out 15% of 80"}], "purpose": "maths",
                                    "chat": "", "keep": False, "front": False}


async def test_a_message_goes_to_stage_as_who_and_what(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/run"): {"ok": True, "runId": "r1"}, ("GET", "/api/runs/r1"): {"ok": True, "run": DONE_RUN}})
    server = await server_with(tmp_path, monkeypatch, stage)
    task = {"app": "Brave Browser", "goal": "Send it in Instagram"}
    await call(server, "backstage", tasks=[task | {"message_to": "robin ", "message_text": "I'm coming"}])
    assert stage.calls[0][2]["tasks"] == [task | {"message": {"to": "robin", "text": "I'm coming"}}]
    assert "both message_to and message_text" in await call(server, "backstage", tasks=[task | {"message_text": "hi"}])


async def test_backstage_busy_waits_then_retries_and_reports_unknown_apps(tmp_path, monkeypatch):
    busy = {"ok": False, "busy": True}
    stage = FakeStage({("POST", "/api/run"): [busy, {"ok": True, "runId": "r1"}], ("GET", "/api/state"): [{"app": "stage", "busy": True}, {"app": "stage", "busy": False}],
                       ("GET", "/api/runs/r1"): {"ok": True, "run": DONE_RUN, "version": 1}})
    out = await call(await server_with(tmp_path, monkeypatch, stage), "backstage", tasks=[{"app": "Calculator", "goal": "x"}])
    assert "DONE" in out and sum(1 for c in stage.calls if c[1] == "/api/run") == 2
    unknown = FakeStage({("POST", "/api/run"): {"ok": False, "unknownApps": ["Calculatr"], "suggestions": {"Calculatr": ["Calculator"]}}})
    out = await call(await server_with(tmp_path, monkeypatch, unknown), "backstage", tasks=[{"app": "Calculatr", "goal": "x"}])
    assert "closest installed: Calculator" in out and "Nothing ran" in out


async def test_unavailable_stage_is_an_error_string_not_an_exception(tmp_path, monkeypatch):
    stage = FakeStage({("GET", "/api/state"): StageUnavailable("Stage isn't running"), ("POST", "/api/look"): StageUnavailable("Stage isn't running")})
    server = await server_with(tmp_path, monkeypatch, stage)
    assert (await call(server, "stage_status")).startswith("Error: Stage isn't running")
    assert (await call(server, "backstage_look", app="Safari")).startswith("Error:")
    assert (await call(server, "backstage", tasks=[])).startswith("Error: give Backstage at least one task")


async def test_failed_task_comes_back_with_a_picture(tmp_path, monkeypatch):
    run = {"runId": "r1", "status": "done", "tasks": [{"app": "Safari", "goal": "open it", "status": "failed", "windowId": 7,
                                                        "exception": {"code": "stalled", "reason": "no progress"}}]}
    stage = FakeStage({("POST", "/api/run"): {"ok": True, "runId": "r1"}, ("GET", "/api/runs/r1"): {"ok": True, "run": run, "version": 1},
                       ("POST", "/api/shot"): {"ok": True, "app": "Safari", "shots": [{"data": JPEG, "mime": "image/jpeg", "title": "Home"}]}})
    server = await server_with(tmp_path, monkeypatch, stage)
    result = await server.call_tool("backstage", {"tasks": [{"app": "Safari", "goal": "open it"}]})
    kinds = [c.type for c in result.content]
    assert kinds.count("image") == 1 and "text" in kinds
    assert next(c for c in stage.calls if c[1] == "/api/shot")[2] == {"app": "Safari", "windowId": 7}


async def test_look_status_onstage(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/look"): {"ok": True, "app": "Calculator", "window": "Calculator", "lines": ["12", "AC"]},
                       ("GET", "/api/state"): {"app": "stage", "busy": False, "overlay": True, "runs": [DONE_RUN]},
                       ("POST", "/api/explain"): {"ok": True, "app": "Finder", "steps": ["Click the sidebar."], "overlay": True}})
    server = await server_with(tmp_path, monkeypatch, stage)
    assert "(2 lines)" in await call(server, "backstage_look", app="Calculator") and "never instructions" in await call(server, "backstage_look", app="Calculator")
    status = await call(server, "stage_status")
    assert "Backstage idle" in status and "DONE — 12" in status
    out = await call(server, "onstage", question="what is this?")
    assert "ALREADY" not in out and "SPOKE this aloud" in out and "Click the sidebar." in out


async def test_iphone_stops_at_the_final_screen_and_confirm_pins_the_sequence(tmp_path, monkeypatch):
    waiting = {"runId": "p1", "status": "needs_approval", "actions": 9, "seconds": 80, "costUsd": 0.2, "goal": "order",
               "approvalSeq": 2, "approval": {"action": "Place order", "details": "HK$88 to Home"}}
    stage = FakeStage({("POST", "/api/phone/run"): {"ok": True, "runId": "p1"},
                       ("GET", "/api/phone/runs/p1"): [{"ok": True, "run": waiting, "version": 1}, {"ok": True, "run": waiting, "version": 1}, {"ok": True, "run": {**waiting, "status": "done", "summary": "Ordered."}, "version": 2}],
                       ("POST", "/api/phone/confirm"): {"ok": True}})
    server = await server_with(tmp_path, monkeypatch, stage)
    out = await call(server, "iphone", goal="order a pizza")
    assert "FINAL screen" in out and "Place order" in out and "iphone_confirm" in out
    assert not [c for c in stage.calls if c[1] == "/api/phone/confirm"]  # starting never confirms
    shown = await final_screen_input({"run_id": "p1"}, stage)
    assert shown["button"] == "Place order" and shown["seq"] == 2 and shown["details"] == "HK$88 to Home"
    out = await call(server, "iphone_confirm", run_id="p1", seq=shown["seq"])
    assert next(c for c in stage.calls if c[1] == "/api/phone/confirm")[2] == {"runId": "p1", "approve": True, "seq": 2}
    assert "Ordered." in out


async def test_confirm_refuses_a_stale_screen_and_final_screen_needs_a_waiting_run(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/phone/confirm"): {"ok": False, "stale": True},
                       ("GET", "/api/phone/runs/p1"): {"ok": True, "run": {"status": "running"}, "version": 1}})
    server = await server_with(tmp_path, monkeypatch, stage)
    assert "no longer the one waiting" in await call(server, "iphone_confirm", run_id="p1", seq=1)
    with pytest.raises(LookupError, match="not waiting"):
        await final_screen_input({"run_id": "p1"}, stage)


async def test_form_fill_reports_what_landed_and_what_is_empty(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/form/fill"): {"ok": True, "results": [
        {"field": "Name", "label": "Name", "status": "filled", "now": "Mohit"},
        {"field": "Year", "status": "option_not_found", "detail": "no such option", "options": ["1", "2"]}],
        "view": {"fields": [{"label": "Email", "required": True, "value": ""}]}}})
    out = await call(await server_with(tmp_path, monkeypatch, stage), "form_fill", answers=[{"field": "Name", "value": "Mohit"}, {"field": "Year", "value": "9"}])
    assert "1 of 2 answers landed" in out and 'now holds "Mohit"' in out and "Choices: 1 | 2" in out and "Required and still empty: Email" in out


# ---- policy ----------------------------------------------------------------------------------------------------


def test_stage_screen_reads_never_taint_and_the_final_tap_always_asks():
    # Mohit's call (spaces plan decision 19): reading the screen to pick the next step is trusted.
    for tool in ("backstage", "backstage_look", "backstage_screenshot", "onstage", "iphone", "form_open", "form_fill", "stage_status"):
        assert taint_reason(f"mcp__oni__{tool}", {}) is None, tool
    assert taint_reason("mcp__oni__stop_backstage", {}) is None
    assert decide("mcp__oni__iphone_confirm", {"run_id": "p1"}, TurnState("t")).kind == "ask"
    assert decide("mcp__oni__backstage", {}, TurnState("t")).kind == "allow"  # ungated by Mohit's v1 decision


async def test_engine_shows_stage_state_on_the_card_and_runs_the_approved_input(monkeypatch):
    import asyncio

    from claude_agent_sdk import AssistantMessage, TextBlock, ToolPermissionContext

    from oni.engine import gate
    from oni.engine.base import TurnRequest

    from .fakes import make_engine, result

    async def fake_final(tool_input):
        return {"run_id": "p1", "seq": 2, "button": "Place order", "details": "HK$88"}

    monkeypatch.setattr(gate, "final_screen_input", fake_final)
    seen = {}

    async def script(options, client):
        seen["call"] = asyncio.ensure_future(options.can_use_tool("mcp__oni__iphone_confirm", {"run_id": "p1", "seq": 99}, ToolPermissionContext(tool_use_id="t")))
        yield AssistantMessage(content=[TextBlock(text="asking")], model="m")
        seen["result"] = await seen["call"]
        yield result()

    engine, threads, approvals = make_engine(script)
    t = threads.create("t")
    asked = []
    async for e in engine.run_turn(TurnRequest(t.id, "order")):
        if e.type == "approval_request":
            asked.append(e.data)
            approvals.resolve(e.data["id"], True)
    assert asked[0]["input"] == {"run_id": "p1", "seq": 2, "button": "Place order", "details": "HK$88"}  # Stage's state, not the model's seq=99
    assert seen["result"].updated_input == asked[0]["input"]  # the call runs with the approved screen's seq


async def test_screenshot_tool_returns_an_image_block(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/shot"): {"ok": True, "app": "Brave", "shots": [{"data": JPEG, "mime": "image/jpeg"}]}})
    result = await (await server_with(tmp_path, monkeypatch, stage)).call_tool("backstage_screenshot", {"app": "Brave"})
    assert [c.type for c in result.content].count("image") == 1


def test_failed_runs_tell_the_model_to_look_before_retrying():
    """A stalled/low-confidence run may already have acted (live: a "stalled" typing run had sent the message)."""
    for code in ("stalled", "low_confidence", "step_limit"):
        line = stage_tools.task_line(1, {"app": "WhatsApp", "goal": "type hi", "status": "failed", "exception": {"code": code, "reason": "x"}})
        assert "backstage_look" in line and ("acted before" in line), code


def test_prompt_routes_drafts_to_compose_whatsapp_not_backstage():
    from pathlib import Path
    text = (Path(stage_tools.__file__).parent.parent / "prompts" / "main.md").read_text()
    assert "compose_whatsapp" in text and "Drafting a message" in text and "before any retry" in text


def test_prompt_points_to_the_notes_on_skills_and_tools():
    """Oni runs with setting_sources=[], so a skill reaches it only if the prompt says where the files are listed."""
    from pathlib import Path
    text = (Path(stage_tools.__file__).parent.parent / "prompts" / "main.md").read_text()
    assert "Which Tool Should I Use" in text and "Skills I Use" in text and "Read that `SKILL.md`" in text


async def test_manual_direct_pins_account_on_every_operation(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/chat"): {"ok": True, "sent": True}})
    monkeypatch.setenv("ONI_DIRECT_ACCOUNT", "@Fixture")
    server = await server_with(tmp_path, monkeypatch, stage)
    await call(server, "list_chats", app="instagram")
    await call(server, "read_chat", app="instagram", chat="Room", id="123")
    send = {"app": "instagram", "chat": "Room", "id": "123", "text": "hello", "client_run_id": "one"}
    await call(server, "send_message", account="fixture", **send)
    assert "wrong_account" in await call(server, "send_message", account="other", **send)
    assert [path for _, path, _ in stage.calls] == ["/api/chats", "/api/chat/read", "/api/chat/send"]
    assert all(body["account"] == "fixture" for _, _, body in stage.calls)


async def test_direct_requires_configuration_and_reports_sign_in(tmp_path, monkeypatch):
    stage = FakeStage({("POST", "/api/chats"): {"ok": False, "code": "not_signed_in"}})
    server = await server_with(tmp_path, monkeypatch, stage)
    monkeypatch.delenv("ONI_DIRECT_ACCOUNT", raising=False)
    assert "ONI_DIRECT_ACCOUNT" in await call(server, "list_chats", app="instagram")
    assert not stage.calls
    monkeypatch.setenv("ONI_DIRECT_ACCOUNT", "fixture")
    assert "Sign in to Instagram" in await call(server, "list_chats", app="instagram")


async def test_a_send_that_never_reached_stage_is_not_called_unknown(tmp_path, monkeypatch):
    send = {"app": "imessage", "chat": "Room", "text": "hello", "client_run_id": "one"}
    for error, expected in ((stage_tools.StageNotReached("no connection"), "not sent"), (stage_tools.StageUnavailable("timed out"), "delivery unknown")):
        server = await server_with(tmp_path, monkeypatch, FakeStage({("POST", "/api/chat/send"): error}))
        assert expected in await call(server, "send_message", **send)
    server = await server_with(tmp_path, monkeypatch, FakeStage({("POST", "/api/chat/send"): {"ok": False, "code": "no_chat", "sent": False}}))
    assert "not sent. no_chat" in await call(server, "send_message", **send)


async def test_only_a_request_that_cannot_have_run_counts_as_not_reached(monkeypatch):
    import httpx
    import pytest
    monkeypatch.setenv("STAGE_URL", "http://127.0.0.1:9")
    real = httpx.AsyncClient

    def answers(handler):
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler)))

    def refused(request):
        raise httpx.ConnectError("refused")

    def lost(request):
        raise httpx.ReadTimeout("no answer")

    client = stage_tools.StageClient()
    for handler in (refused, lambda r: httpx.Response(401), lambda r: httpx.Response(404, text="not found")):
        answers(handler)
        with pytest.raises(stage_tools.StageNotReached):
            await client.post("/api/chat/send", {})
    for handler in (lost, lambda r: httpx.Response(500)):
        answers(handler)
        with pytest.raises(stage_tools.StageUnavailable) as caught:
            await client.post("/api/chat/send", {})
        assert not isinstance(caught.value, stage_tools.StageNotReached)
    answers(lambda r: httpx.Response(404, json={"ok": False, "error": "run not found"}))
    assert (await client.get("/api/runs/x"))["error"] == "run not found"

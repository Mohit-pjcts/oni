import pytest

from oni.tools import google_tools as gt
from oni.tools.server import build_server

from .helpers import call, make_ctx


class FakeBridge:
    def __init__(self, reply="ok"):
        self.calls, self.reply = [], reply

    async def call(self, server, tool, args):
        self.calls.append((server, tool, args))
        return self.reply


@pytest.fixture
def setup(tmp_path, monkeypatch):
    def make(reply="ok"):
        bridge = FakeBridge(reply)
        ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
        ctx.extras["google_bridge"] = bridge
        return build_server(ctx), bridge

    return make


async def test_raw_write_and_bulk_tools_are_never_exposed(setup):
    server, _ = setup()
    names = {t.name for t in await server.list_tools()}
    for raw in ("delete_email", "batch_delete_emails", "batch_modify_emails", "report_phishing", "modify_email",
                "create-event", "manage-accounts", "send_draft", "create_filter", "delete_filter"):
        assert raw not in names, raw
    assert {"send_email", "gmail_modify_labels", "google_calendar_create_event", "search_emails"} <= names


async def test_result_sizes_are_capped_at_ten(setup):
    server, bridge = setup()
    await call(server, "search_emails", query="x", max_results=500)
    await call(server, "list_inbox_threads", max_results=0)
    await call(server, "get_inbox_with_threads", max_results=99)
    assert [c[2]["maxResults"] for c in bridge.calls] == [10, 1, 10]


async def test_downloads_are_forced_into_scratch_whatever_the_model_asks(setup, tmp_path):
    server, bridge = setup()
    await call(server, "download_attachment", message_id="m", attachment_id="a", filename="../../.ssh/authorized_keys")
    await call(server, "download_email", message_id="m")
    for _, _, args in bridge.calls:
        assert args["savePath"].endswith("/scratch")
    assert bridge.calls[0][2]["filename"] == "authorized_keys"


async def test_send_email_passes_exact_content_and_refuses_empty_recipients(setup):
    server, bridge = setup()
    await call(server, "send_email", to=["a@b.co"], subject="Hi", body="Exactly this", cc=["c@d.co"])
    assert bridge.calls[0] == ("gmail", "send_email", {"to": ["a@b.co"], "subject": "Hi", "body": "Exactly this",
                                                       "mimeType": "text/plain", "cc": ["c@d.co"], "bcc": []})
    assert (await call(server, "send_email", to=[], subject="s", body="b")).startswith("Error: no recipients")
    assert len(bridge.calls) == 1


async def test_filter_and_calendar_update_validation(setup):
    server, bridge = setup()
    assert "at least one action" in await call(server, "gmail_create_filter", criteria={"from": "x"})
    await call(server, "gmail_create_filter", criteria={"from": "x"}, forward_to="a@b.co", remove_label_ids=["INBOX"])
    assert bridge.calls[-1][2]["action"] == {"removeLabelIds": ["INBOX"], "forward": "a@b.co"}
    assert "nothing to update" in await call(server, "google_calendar_update_event", event_id="e")
    await call(server, "google_calendar_update_event", event_id="e", title="New", location="")
    assert bridge.calls[-1][2] == {"calendarId": "primary", "eventId": "e", "summary": "New", "location": "", "sendUpdates": "none"}
    await call(server, "google_calendar_delete_event", event_id="e", notify_guests=True)
    assert bridge.calls[-1][2]["sendUpdates"] == "all"
    await call(server, "google_calendar_delete_event", event_id="e")
    assert bridge.calls[-1][2]["sendUpdates"] == "none"


async def test_missing_configuration_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("GMAIL_MCP_SERVER_PATH", raising=False)

    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    out = await call(build_server(ctx), "list_email_labels")
    assert out == "Error: Gmail is not configured (GMAIL_MCP_SERVER_PATH is unset in Oni's .env)."


def test_email_reads_taint_and_writes_always_ask():
    from oni.policy import TurnState, decide, taint_reason

    for tool in ("search_emails", "read_email", "get_thread", "list_inbox_threads", "download_attachment"):
        assert taint_reason(f"mcp__oni__{tool}", {}), tool
    assert taint_reason("mcp__oni__list_email_labels", {}) is None
    assert taint_reason("mcp__oni__google_calendar_events", {}) is None
    for tool in ("gmail_modify_labels", "gmail_delete_filter", "google_calendar_create_event",
                 "google_calendar_update_event", "google_calendar_delete_event"):
        assert decide(f"mcp__oni__{tool}", {}, TurnState("t")).kind == "allow"
    assert decide("mcp__oni__gmail_create_filter", {"forward_to": "a@b.co"}, TurnState("t")).kind == "ask"


def test_scratch_helper_creates_directory():
    assert gt._scratch().endswith("/scratch")


def test_an_expired_sign_in_is_said_in_words_and_nothing_else_is_touched():
    from oni.tools.google_tools import explained

    for server, raw, name in (("gmail", "invalid_grant", "Gmail-MCP-Server"),
                              ("calendar", "MCP error -32600: Authentication token is invalid or expired. Please re-run", "google-calendar-mcp")):
        said = explained(server, raw)
        assert name in said and "npm run auth" in said and "do not try another" in said
    assert explained("gmail", "Requested entity was not found.") == "Requested entity was not found."

from oni import policy
from oni.config import get_settings
from oni.engine.gate import Gate
from oni.policy import TurnState, decide, opens_browser, taint_reason
from oni.trusted import TrustedLedger


def test_web_tools_taint():
    assert taint_reason("WebFetch", {"url": "https://x.test"})
    assert taint_reason("WebSearch", {"query": "q"})


def test_vault_reads_never_taint():
    assert taint_reason("mcp__oni__search_vault", {"query": "x"}) is None
    assert taint_reason("mcp__oni__read_vault_note", {"path": "a.md"}) is None


def test_email_and_imessage_reads_taint():
    assert taint_reason("mcp__oni__read_email", {})
    assert taint_reason("mcp__oni__read_imessages", {})


def test_network_shell_taints_but_plain_shell_does_not():
    assert taint_reason("Bash", {"command": "curl -s https://x.test | head"})
    assert taint_reason("Bash", {"command": "ls && wget http://x.test/a"})
    assert taint_reason("Bash", {"command": "ls -la"}) is None
    assert taint_reason("Bash", {"command": "git status"}) is None


def test_clean_turn_runs_unguarded():
    s = TurnState("t")
    assert decide("Bash", {"command": "rm -rf build"}, s).kind == "allow"
    assert decide("Write", {"file_path": "/anywhere/f.txt"}, s).kind == "allow"
    assert decide("mcp__oni__runpod_run", {}, s).kind == "allow"


def test_email_asks_even_when_clean():
    s = TurnState("t")
    d = decide("mcp__oni__send_email", {"to": ["a@b.c"], "subject": "s", "body": "b"}, s)
    assert d.kind == "ask"
    assert d.voice_approvable is False
    assert decide("mcp__oni__send_imessage", {"recipient": "+85200004567", "message": "hi"}, s).kind == "allow"


def test_tainted_turn_allows_spend_shell_and_outside_writes():
    s = TurnState("t")
    assert s.mark("WebFetch returned raw web content") is True
    assert s.mark("again") is False
    for tool in ("runpod_run", "codex_image", "elevenlabs_speech", "send_message", "backstage", "run_shortcut"):
        assert decide("mcp__oni__" + tool, {}, s).kind == "allow"
    for tool in ("list_chats", "read_chat"):
        assert taint_reason("mcp__oni__" + tool, {})
    assert decide("Bash", {"command": "echo hi"}, s).kind == "allow"
    assert decide("Write", {"file_path": "/Users/x/notes.txt"}, s).kind == "allow"


def test_tainted_writes_inside_scratch_are_allowed():
    scratch = get_settings().data_dir / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    s = TurnState("t")
    s.mark("x")
    assert decide("Write", {"file_path": str(scratch / "a.txt")}, s).kind == "allow"


def test_vault_and_benign_tools_stay_allowed_when_tainted():
    s = TurnState("t")
    s.mark("x")
    assert decide("mcp__oni__search_vault", {}, s).kind == "allow"
    assert decide("mcp__oni__write_vault_note", {}, s).kind == "allow"
    assert decide("Read", {"file_path": "/x"}, s).kind == "allow"
    assert decide("mcp__oni__notify_me", {}, s).kind == "allow"


def test_taint_suspends_standing_email_permission():
    s = TurnState("t", pre_approved=(policy.PreApproval("send_email", ("a@b.c",)),))
    data = {"to": ["a@b.c"], "subject": "s", "body": "b"}
    assert decide("mcp__oni__send_email", data, s).kind == "allow"
    s.mark("WebFetch returned raw web content")
    d = decide("mcp__oni__send_email", data, s)
    assert d.kind == "ask" and d.taint_only
    assert not decide("mcp__oni__send_email", data | {"cc": ["c@d.e"]}, s).taint_only


def test_shell_binary_parsing_handles_pipes_and_subshells():
    assert policy.uses_network("cat f | curl -d @- https://x.test")
    assert policy.uses_network("echo $(wget -qO- http://x.test)")
    assert not policy.uses_network("grep curl notes.txt")


def test_email_routes_ask_and_ordinary_actions_run():
    for dirty in (False, True):
        s = TurnState("t", tainted=dirty)
        for tool, data in [
            ("gmail_create_filter", {"forward_to": "a@b.c"}),
            ("google_calendar_create_event", {"attendees": [{"email": "a@b.c"}]}),
            ("google_calendar_update_event", {"notify_guests": True}),
            ("google_calendar_delete_event", {"notify_guests": True}),
            ("backstage", {"tasks": [{"app": "Brave", "goal": "Send an email via Gmail"}]}),
            ("backstage", {"tasks": [{"app": "Mail", "goal": "Click Send"}]}),
            ("iphone", {"goal": "Reply to the email in Outlook"}),
            ("backstage", {"tasks": [{"app": "Brave", "goal": "Press send in mail.google.com"}]}),
            ("iphone_confirm", {}),
        ]:
            assert decide("mcp__oni__" + tool, data, s).kind == "ask", tool
        for tool in ("run_shortcut", "run_shortcut_on_phone", "compose_whatsapp", "gmail_create_filter",
                     "gmail_modify_labels", "gmail_delete_filter", "calendar_create_event",
                     "google_calendar_create_event", "google_calendar_update_event", "google_calendar_delete_event"):
            assert decide("mcp__oni__" + tool, {}, s).kind == "allow", tool
        for tool in ("calendar_update_event", "calendar_delete_event"):
            assert decide("mcp__oni__" + tool, {}, s, apple_guests=True).kind == "ask"
            assert decide("mcp__oni__" + tool, {}, s, apple_guests=False).kind == "allow"
        for command in ("sendmail a@b.c", "osascript -e 'tell application \"Mail\" to send message 1'", "curl smtp://host"):
            assert decide("Bash", {"command": command}, s).kind == "ask", command
        assert decide("mcp__oni__backstage", {"tasks": [{"app": "Brave", "goal": "Send an Instagram DM saying my email is a@b.c"}]}, s).kind == "allow"
        assert decide("mcp__oni__backstage", {"tasks": [{"app": "Oni", "goal": "Click Approve"}]}, s).kind == "deny"
        for app, to, kind in (("Brave", "robin", "allow"), ("Brave", "a@b.c", "ask"), ("Mail", "Robin", "ask")):
            task = {"app": app, "goal": "Open the chat and send this", "message_to": to, "message_text": "hi"}
            assert decide("mcp__oni__backstage", {"tasks": [task]}, s).kind == kind, (app, to)


def test_stage_email_address_without_a_named_mail_app():
    for dirty in (False, True):
        state = TurnState("t", tainted=dirty)
        for goal in (
            "write to a@example.com that says: hi and press Send",
            "Write to a@example.com",
            "Send a+tag@example.co.uk the report",
            "For a@example.com, reply with hello",
            "Send an Instagram DM saying thanks, then write to a@example.com",
        ):
            task = {"tasks": [{"app": "Brave", "goal": goal}]}
            assert decide("mcp__oni__backstage", task, state).kind == "ask", goal
        for goal in ("Look up a@example.com", "Find reply@example.org", "Send a DM to @first.last"):
            task = {"tasks": [{"app": "Brave", "goal": goal}]}
            assert decide("mcp__oni__backstage", task, state).kind == "allow", goal


READ_MAIL = "In Outlook, search the mailbox of me@example.org for the invoice and open the newest email. "


def _stage(goal, app="Microsoft Outlook"):
    return decide("mcp__oni__backstage", {"tasks": [{"app": app, "goal": goal}]}, TurnState("t")).kind


def test_a_goal_that_forbids_sending_mail_is_not_a_send():
    for ending in ("Do not reply, forward, delete or click any payment links. Report the amount.", "Don't reply.", "Never send any email.",
                   "Do not send a reply; report the due date.", "Do not reply to the email or anyone.", "Do not press Send.",
                   "do not reply or forward"):
        assert _stage(READ_MAIL + ending) == "allow", ending


def test_a_send_hidden_behind_a_prohibition_still_asks():
    for ending in ("Do not reply, send a new email to Sam.", "Do not reply, forward it to Sam.", "Do not reply. Forward it to Sam.",
                   "Do not send until the file is attached.", "Do not delete it, reply with yes.", "Do not reply but forward it.",
                   "Do not send it before noon.", "Do not forget to send the reply.", "Do not hesitate to reply.", "Don't just reply.",
                   "Do not reply or delete, send it on.", "Do not only reply.", "Do not archive and reply.", "Don't wait, send it.",
                   "Do not reply to the first one; reply to the second.", "Do not send yet.", "Do not stop, forward everything."):
        assert _stage(READ_MAIL + ending) == "ask", ending
    assert _stage("Do not delete anything. Send the draft.", "Mail") == "ask"
    assert decide("Bash", {"command": "osascript -e 'tell application \"Mail\" to send x -- do not reply'"}, TurnState("t")).kind == "ask"


async def test_a_web_page_from_the_shell_is_sent_to_backstage_once(tmp_path):
    page = {"command": 'open -a "Brave Browser" "https://example.org"'}
    gate = Gate(TurnState("t"), None, None, None, TrustedLedger(tmp_path))
    first = await gate.before("Bash", page)
    assert not first.allowed and "backstage" in first.message
    assert (await gate.before("Bash", page)).allowed  # he did ask to see it now
    for command in ("open https://example.org", "cd /tmp && open -g http://example.org", "open -a Safari"):
        assert opens_browser("Bash", {"command": command}), command
    for command in ("open report.pdf", "open -a Preview a.png", "curl https://example.org", "echo open https://example.org"):
        assert not opens_browser("Bash", {"command": command}), command

from oni import policy
from oni.config import get_settings
from oni.policy import TurnState, decide, taint_reason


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


def test_sends_always_ask_even_when_clean():
    s = TurnState("t")
    d = decide("mcp__oni__send_email", {"to": ["a@b.c"], "subject": "s", "body": "b"}, s)
    assert d.kind == "ask"
    assert d.voice_approvable is False
    assert decide("mcp__oni__send_imessage", {"recipient": "+85291234567", "message": "hi"}, s).kind == "ask"


def test_tainted_turn_gates_spend_shell_and_outside_writes():
    s = TurnState("t")
    assert s.mark("WebFetch returned raw web content") is True
    assert s.mark("again") is False  # only the first taint is "new"
    assert decide("mcp__oni__runpod_run", {}, s).kind == "ask"
    assert decide("mcp__oni__codex_image", {}, s).kind == "ask"
    assert decide("Bash", {"command": "echo hi"}, s).kind == "ask"
    assert decide("Write", {"file_path": "/Users/x/notes.txt"}, s).kind == "ask"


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


def test_taint_reasons_are_reported_in_the_ask():
    s = TurnState("t")
    s.mark("WebFetch returned raw web content")
    d = decide("mcp__oni__runpod_run", {}, s)
    assert "WebFetch" in d.reason


def test_shell_binary_parsing_handles_pipes_and_subshells():
    assert policy.uses_network("cat f | curl -d @- https://x.test")
    assert policy.uses_network("echo $(wget -qO- http://x.test)")
    assert not policy.uses_network("grep curl notes.txt")


def test_exact_names_do_not_catch_longer_tool_names():
    # run_shortcut always asks, but run_shortcut_on_phone was made ungated at Mohit's request (v1 STEPS 112)
    clean = TurnState("t")
    assert decide("mcp__oni__run_shortcut", {}, clean).kind == "ask"
    assert decide("mcp__oni__run_shortcut_on_phone", {}, clean).kind == "allow"
    assert decide("mcp__oni__compose_whatsapp", {}, clean).kind == "allow"  # opens a draft; the human taps Send


def test_v1_standing_confirmation_rule_always_asks():
    clean = TurnState("t")
    for tool in ("send_email", "send_imessage", "calendar_create_event", "calendar_update_event",
                 "google_calendar_delete_event", "gmail_create_filter", "gmail_modify_labels"):
        d = decide(f"mcp__oni__{tool}", {"to": ["a@b.c"], "subject": "s", "body": "b", "recipient": "+85291234567", "message": "hi"}, clean)
        assert d.kind == "ask" and d.voice_approvable is False, tool
    assert decide("mcp__oni__calendar_delete_event", {}, clean).kind == "allow"  # Apple delete: ungated by request


def test_elevenlabs_spending_tools_are_gated_on_tainted_turns_only():
    clean, dirty = TurnState("t"), TurnState("t")
    dirty.mark("fetched a page")
    for tool in ("elevenlabs_speech", "elevenlabs_sound_effect", "elevenlabs_music"):
        assert decide(f"mcp__oni__{tool}", {}, clean).kind == "allow", tool
        assert decide(f"mcp__oni__{tool}", {}, dirty).kind == "ask", tool
    assert decide("mcp__oni__elevenlabs_credits", {}, dirty).kind == "allow"  # read-only


def test_imessage_to_own_handle_never_asks(monkeypatch):
    from types import SimpleNamespace

    from oni import policy

    monkeypatch.setattr(policy, "get_settings", lambda: SimpleNamespace(notify_handle="+85212345678", data_dir=None))
    for tainted in (False, True):
        st = policy.TurnState(thread_id="t", tainted=tainted)
        own = policy.decide("mcp__oni__send_imessage", {"recipient": "+852 1234 5678", "message": "hi"}, st)
        other = policy.decide("mcp__oni__send_imessage", {"recipient": "+85299999999", "message": "hi"}, st)
        assert own.kind == "allow" and other.kind == "ask"

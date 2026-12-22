"""Taint by source (spaces plan decisions 18–19): only unknown sources taint; Oni/ folders count as scratch."""

from __future__ import annotations

from pathlib import Path

from oni import policy
from oni.policy import TurnState, decide, taint_reason
from oni.spaces import TrustedSources

TRUSTED = TrustedSources(sites=["moodle.uni.example", "*.uni.example"], email_senders=["*@uni.example"], contacts_trusted=True)


def test_known_sites_do_not_taint_unknown_ones_do() -> None:
    assert taint_reason("mcp__oni__fetch_web", {"url": "https://moodle.uni.example/x"}, trusted=TRUSTED) is None
    assert taint_reason("mcp__oni__browse_open", {"url": "https://www.uni.example/"}, trusted=TRUSTED) is None
    assert "not a trusted site" in taint_reason("mcp__oni__fetch_web", {"url": "https://evil.com"}, trusted=TRUSTED)
    # Without the trusted list (old callers), every web read still taints.
    assert taint_reason("mcp__oni__fetch_web", {"url": "https://moodle.uni.example/x"})


def test_saved_contacts_do_not_taint_raw_numbers_do() -> None:
    assert taint_reason("mcp__oni__read_imessages", {"contact": "Ingrid"}, trusted=TRUSTED) is None
    assert taint_reason("mcp__oni__read_imessages", {"contact": "+852 1234 5678"}, trusted=TRUSTED)
    assert taint_reason("mcp__oni__read_whatsapp", {"contact": "stranger@x.com"}, trusted=TRUSTED)
    no_contacts = TrustedSources(contacts_trusted=False)
    assert taint_reason("mcp__oni__read_imessages", {"contact": "Ingrid"}, trusted=no_contacts)


def test_email_from_trusted_senders_only() -> None:
    known = "From: Prof Lee <lee@uni.example>\nSubject: exam\n\nbody"
    mixed = known + "\n---\nFrom: spam@evil.com\n"
    assert taint_reason("mcp__oni__read_email", {}, response=known, trusted=TRUSTED) is None
    assert taint_reason("mcp__oni__read_email", {}, response=mixed, trusted=TRUSTED)
    assert taint_reason("mcp__oni__read_email", {}, response="no headers", trusted=TRUSTED)


def test_space_output_folder_counts_like_scratch(tmp_path: Path, monkeypatch) -> None:
    out = tmp_path / "MATH9100" / "Oni"
    monkeypatch.setattr(policy, "OUTPUT_DIRS", [out])
    tainted = TurnState("t", tainted=True, taint_reasons=["web"])
    assert decide("Write", {"file_path": str(out / "notes.md")}, tainted).kind == "allow"
    d = decide("Write", {"file_path": str(tmp_path / "MATH9100" / "lecture.pdf")}, tainted)
    assert d.kind == "ask" and d.taint_only
    assert decide("Write", {"file_path": str(out / ".." / "escape.md")}, tainted).kind == "ask"
    send = decide("mcp__oni__send_imessage", {"recipient": "a", "message": "b"}, tainted)
    assert send.kind == "ask" and not send.taint_only  # sends always ask, Untaint never releases them


def test_trusted_note_edit_always_asks():
    from oni.policy import TurnState, decide

    for tainted in (False, True):
        state = TurnState("test", tainted=tainted)
        for tool, args in [("Edit", {"file_path": "/vault/Oni — Trusted Sources.md"}),
                           ("mcp__oni__update_vault_note", {"note": "Oni — Trusted Sources"})]:
            decision = decide(tool, args, state)
            assert decision.kind == "ask" and not decision.taint_only

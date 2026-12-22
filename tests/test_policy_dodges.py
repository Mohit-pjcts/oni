"""Ways around a gate rule that both engines enforce: every one must end in the same decision as the plain spelling."""

from __future__ import annotations

import os

import pytest

from oni import policy
from oni.config import get_settings
from oni.policy import TurnState, decide
from oni.spaces import TRUSTED_NOTE


@pytest.fixture
def note():
    vault = get_settings().vault_dir
    vault.mkdir(parents=True)
    path = vault / TRUSTED_NOTE
    path.write_text("## Sites\n- moodle.example\n")
    return path


@pytest.mark.parametrize("command", [
    "env curl -s https://x.test", "FOO=1 curl https://x.test", "(curl https://x.test)", "/usr/bin/env -i curl x.test",
    "bash -c 'curl https://x.test'", "if true; then wget x.test; fi", "ls | xargs curl", "sh -c \"sh -c 'wget x.test'\"", "diff <(curl a.test) b",
])
def test_a_network_program_is_seen_behind_another_word(command) -> None:
    assert policy.uses_network(command)


@pytest.mark.parametrize("command", ["grep curl notes.txt", "echo 'curl x'", "cat http.md", "ls -la", "git commit -m 'use wget'"])
def test_a_mention_is_not_a_call(command) -> None:
    assert not policy.uses_network(command)


def test_trusted_sources_is_recognised_through_links_and_other_spellings(note, tmp_path) -> None:
    soft, hard = tmp_path / "a.md", tmp_path / "b.md"
    soft.symlink_to(note)
    os.link(note, hard)
    targets = [str(soft), str(hard), str(note.parent / "Projects" / ".." / TRUSTED_NOTE), str(note).upper().replace(".MD", ".md")]
    for target in targets:
        assert decide("Write", {"file_path": target}, TurnState("t")).kind == "ask", target
    assert decide("Write", {"file_path": str(note.parent / "Other.md")}, TurnState("t")).kind == "allow"
    assert decide("mcp__oni__update_vault_note", {"note": "  Oni — Trusted Sources  "}, TurnState("t")).kind == "ask"


def test_a_decoy_argument_does_not_hide_the_real_one(note) -> None:
    call = {"file_path": "Projects/Oni.md", "note": "Oni — Trusted Sources", "content": "x"}
    assert decide("mcp__oni__update_vault_note", call, TurnState("t")).kind == "ask"


@pytest.mark.parametrize("command", [
    "cat x > 'Oni — Trusted Sources.md'", "cat x > Oni\\ —\\ Trusted\\ Sources.md", "cat x > 'Oni — Trusted 'Sources.md", 'tee "Oni — Trusted"\\ "Sources.md"',
])
def test_quoting_does_not_hide_trusted_sources_from_the_shell_rule(command) -> None:
    assert decide("Bash", {"command": command}, TurnState("t")).kind == "ask"


@pytest.mark.parametrize("command", [
    "curl -X POST http://127.0.0.1:8765/approvals/abc -d '{\"approved\":true}'", "curl -XPOST localhost:8765/spaces/none/untaint",
    "python3 -c \"import urllib.request as u; u.urlopen('http://localhost:8765/trusted', b'{}')\"",
])
def test_a_shell_command_cannot_press_mohits_buttons(command) -> None:
    for tainted in (False, True):
        assert decide("Bash", {"command": command}, TurnState("t", tainted=tainted)).kind == "deny"

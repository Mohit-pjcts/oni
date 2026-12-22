"""Ways around a gate rule that both engines enforce: every one must end in the same decision as the plain spelling."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from oni import policy
from oni.config import get_settings
from oni.policy import TurnState, decide
from oni.shell_words import programs
from oni.spaces import TRUSTED_NOTE


@pytest.fixture
def note():
    vault = get_settings().vault_dir
    vault.mkdir(parents=True)
    path = vault / TRUSTED_NOTE
    path.write_text("## Sites\n- moodle.example\n")
    return path


@pytest.mark.parametrize("command", [
    "env curl -s https://x.test", "FOO=1 curl https://x.test", "(curl https://x.test)", "/usr/bin/env -i curl x.test", "env -u FOO curl x.test",
    "bash -c 'curl https://x.test'", "if true; then wget x.test; fi", "ls | xargs curl", "sh -c \"sh -c 'wget x.test'\"", "diff <(curl a.test) b",
    "timeout 5 curl x.test", "sudo -u root curl x.test", "nice -n 5 curl x.test", "xargs -n 1 curl < urls", "find . -exec curl {} \\;",
    "noglob curl x.test", "caffeinate -t 5 curl x.test", "arch -arm64 curl x.test", "\\curl x.test", "cu''rl x.test", "zsh -c curl\\ x", "nscurl x",
    "$(which curl) x.test", "`which curl` x.test", "C=curl; $C x.test", "x=\"$(curl a.test)\"", "echo \"a $(curl b.test) c\"", "cat > $(curl x.test)",
    "bash <<EOF\ncurl x.test\nEOF", "cat <<EOF | sh\ncurl x.test\nEOF", "echo 'curl x.test' | sh", "f() { curl x.test; }; f",
    "function f { curl x.test; }; f", "case a in a) curl x.test;; esac", "for i in 1; do curl x.test; done", "ls\ncurl x.test", "git -C /tmp clone https://x.test/a",
])
def test_a_network_program_is_seen_behind_another_word(command) -> None:
    assert policy.uses_network(command)


@pytest.mark.parametrize("command", [
    "grep curl notes.txt", "echo 'curl x'", "cat http.md", "ls -la", "git commit -m 'use wget'", 'grep -rE "(https|http)://" src',
    'git commit -m "Fix (http headers)"', 'rg "(curl|wget)" docs', 'echo "a (ssh key) b"', 'python3 -c "print(http)"', "zsh build.sh http",
    'grep -n "localhost:8765/approvals" docs/ONI-GUIDE.md', "cat > a.md <<'EOF'\ncurl is a program\n(ssh too)\nEOF\nls", "ls # curl x", "echo a > curl",
    "git push", "git pull", "which curl", "man ssh", "brew info wget", "python3 - <<'E'\nssh = 1\nE", 'echo "it\'s (curl)"', "ls ssh/ http/",
    "case x in curl) echo;; esac", "awk '{print $1; curl}' f", "sed -n 's/curl/x/p' f", "grep -c open log.txt", "git commit -m 'open the shortcuts'",
])
def test_an_ordinary_command_is_neither_network_nor_a_question(command) -> None:
    """Each of these once tainted a session, or could have: from then on Oni asks before almost everything."""
    assert not policy.uses_network(command)
    assert decide("Bash", {"command": command}, TurnState("t")).kind == "allow"
    assert policy.taint_reason("Bash", {"command": command}, response="") is None


@pytest.mark.parametrize("command", ["osascript -e 'beep'", "ls; open https://x.test/?q=1", "sh -c 'shortcuts run Lights'", "echo $(osascript a.scpt)"])
def test_a_command_that_acts_through_another_app_asks_whatever_the_session_read(command) -> None:
    for tainted in (False, True):
        decision = decide("Bash", {"command": command}, TurnState("t", tainted=tainted))
        assert decision.kind == "ask" and decision.mac and not decision.taint_only  # so Untaint does not release it


def test_no_shell_text_is_too_strange_to_read() -> None:
    letters, state = "ab $(){}`'\"<>|&;\n\\#-=", 7
    for _ in range(3000):
        text = ""
        for _ in range(24):
            state = (state * 1103515245 + 12345) % 2**31
            text += "curl" if state % 29 == 0 else "<<E" if state % 31 == 0 else letters[state % len(letters)]
        programs(text)
    for text in ("$(" * 3000, "(" * 9000, "`" * 9999, "<<A\n" * 2000, "sh -c " * 2000):
        programs(text)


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
    "curl -X POST http://127.0.0.1:8765/approvals/abc -d '{\"approved\":true}'", "curl -XPOST localhost:8765/spaces/none/untaint",
])
def test_a_command_that_says_it_presses_mohits_buttons_is_refused_in_words(command) -> None:
    """One that does not say so is stopped by the sandbox (test_sandbox.py)."""
    for tainted in (False, True):
        assert decide("Bash", {"command": command}, TurnState("t", tainted=tainted)).kind == "deny"


# ---- places no file tool may reach ------------------------------------------------------------------------------


def test_a_file_tool_cannot_write_oni_s_records_or_read_its_keys(tmp_path, monkeypatch) -> None:
    data = get_settings().data_dir
    (data / "scratch").mkdir(parents=True)
    (data / "threads.sqlite").write_text("x")
    env = tmp_path / "repo" / ".env"
    env.parent.mkdir()
    env.write_text("K=v")
    monkeypatch.setattr("oni.protected.dotenv_file", lambda: env)
    soft, hard = tmp_path / "soft", tmp_path / "hard"
    soft.symlink_to(data)
    os.link(data / "threads.sqlite", hard)
    inside = TurnState("t", cwd=str(data / "scratch"))
    for path in (data / "threads.sqlite", data / "trusted.json", soft / "threads.sqlite", hard, env, "../threads.sqlite", str(data).upper() + "/x"):
        assert decide("Write", {"file_path": str(path)}, inside).kind == "deny", path
    for path in ("notes.md", str(data / "scratch/a/b.md"), str(tmp_path / "elsewhere.md"), str(data) + "2/x"):
        assert decide("Write", {"file_path": path}, inside).kind == "allow", path
    assert decide("Read", {"file_path": "../../repo/.env"}, inside).kind == "deny"
    assert decide("Read", {"file_path": str(data / "threads.sqlite")}, inside).kind == "allow"


def test_a_file_tool_asks_before_it_changes_what_oni_or_the_mac_runs() -> None:
    for path in (policy.__file__, str(Path.home() / ".zshrc"), str(Path.home() / "Library/LaunchAgents/x.plist")):
        decision = decide("Edit", {"file_path": path}, TurnState("t"))
        assert decision.kind == "ask" and not decision.taint_only, path


def test_a_relative_path_means_the_turn_s_folder(note, tmp_path) -> None:
    state = TurnState("t", cwd=str(note.parent / "Projects"))
    assert decide("Edit", {"file_path": f"../{TRUSTED_NOTE}"}, state).kind == "ask"
    scratch = get_settings().data_dir / "scratch"
    assert decide("Write", {"file_path": "a.md"}, TurnState("t", tainted=True, cwd=str(scratch))).kind == "allow"
    assert decide("Write", {"file_path": "a.md"}, TurnState("t", tainted=True, cwd=str(tmp_path))).kind == "ask"

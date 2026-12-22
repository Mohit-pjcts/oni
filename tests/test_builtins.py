"""Oni's own file and shell tools, used by the Codex engine: what they do, and that no path or shell trick gets past them."""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from pathlib import Path

import pytest

from oni.engine import builtins as tools
from oni.engine.builtins import Builtins


@pytest.fixture
def here(tmp_path):
    folder = tmp_path / "space"
    folder.mkdir()
    return Builtins(folder.resolve())


async def call(tools_: Builtins, name: str, **args):
    return await tools_.run(name, tools_.settle(name, args))


# ---- shell ------------------------------------------------------------------------------------------------------


async def test_bash_runs_in_the_turns_folder_and_reports_the_exit_code(here) -> None:
    out = await call(here, "Bash", command="pwd; echo oops >&2; exit 3")
    assert str(here.cwd) in out.text and "oops" in out.text and "[exit code 3]" in out.text and not out.ok


async def test_bash_never_sees_a_key(here, monkeypatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "RUNPOD_API_KEY", "GOOGLE_CLIENT_SECRET"):
        monkeypatch.setenv(name, "sk-invented")
    monkeypatch.setenv("KEYBOARD", "ansi")
    out = await call(here, "Bash", command="env")
    assert "sk-invented" not in out.text and "KEYBOARD=ansi" in out.text


def alive(marker: str) -> bool:
    return subprocess.run(["/usr/bin/pgrep", "-f", marker], capture_output=True, check=False).returncode == 0


async def test_a_timeout_kills_the_whole_group(here) -> None:
    out = await call(here, "Bash", command="sleep 61.5 & sleep 61.5", timeout=300)
    assert "stopped after 0.3 seconds" in out.text and not out.ok and not alive("sleep 61.5")


async def test_a_child_left_in_the_background_ends_with_the_command(here) -> None:
    out = await call(here, "Bash", command="nohup sleep 62.5 >/dev/null 2>&1 & echo started")
    assert out.text == "started" and not alive("sleep 62.5")


async def test_cancelling_the_turn_kills_the_command(here) -> None:
    task = asyncio.create_task(call(here, "Bash", command="sleep 63.5"))
    while not alive("sleep 63.5"):
        await asyncio.sleep(0.02)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not alive("sleep 63.5")


async def test_long_output_keeps_both_ends(here) -> None:
    out = await call(here, "Bash", command="echo first; yes x | head -c 900000; echo; echo last")
    assert out.text.startswith("first") and out.text.endswith("last") and len(out.text) < tools.MAX_CHARS + 200


async def test_the_shell_prefix_wraps_every_command(here, tmp_path) -> None:
    wrapper = tmp_path / "wrap.sh"
    wrapper.write_text('#!/bin/sh\necho wrapped\nexec /bin/zsh -c "$*"\n')
    wrapper.chmod(0o755)
    assert (await call(Builtins(here.cwd, str(wrapper)), "Bash", command="echo hi")).text == "wrapped\nhi"


# ---- files ------------------------------------------------------------------------------------------------------


async def test_read_numbers_lines_and_pages_through_a_long_file(here) -> None:
    (here.cwd / "a.txt").write_text("\n".join(f"line {n}" for n in range(1, 11)))
    out = await call(here, "Read", file_path="a.txt", offset=3, limit=2)
    assert out.text.splitlines()[:2] == ["     3\tline 3", "     4\tline 4"] and "10 lines in all" in out.text


async def test_read_shows_a_picture_and_refuses_a_binary(here) -> None:
    (here.cwd / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0")
    (here.cwd / "a.bin").write_bytes(b"\0\1\2")
    assert (await call(here, "Read", file_path="a.png")).images[0].startswith("data:image/png;base64,")
    assert "binary" in (await call(here, "Read", file_path="a.bin")).text


async def test_a_pdf_without_the_program_says_so(here, monkeypatch) -> None:
    (here.cwd / "a.pdf").write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    out = await call(here, "Read", file_path="a.pdf")
    assert not out.ok and "pdftotext" in out.text


async def test_write_and_edit_need_a_read_first(here) -> None:
    (here.cwd / "a.txt").write_text("one two one")
    assert "read" in (await call(here, "Write", file_path="a.txt", content="x")).text
    assert "read" in (await call(here, "Edit", file_path="a.txt", old_string="two", new_string="2")).text
    await call(here, "Read", file_path="a.txt")
    assert "occurs 2 times" in (await call(here, "Edit", file_path="a.txt", old_string="one", new_string="1")).text
    assert (await call(here, "Edit", file_path="a.txt", old_string="two", new_string="2")).ok
    assert (await call(here, "Edit", file_path="a.txt", old_string="one", new_string="1", replace_all=True)).ok
    assert (here.cwd / "a.txt").read_text() == "1 2 1"
    os.utime(here.cwd / "a.txt", (1, 1))
    assert "changed since" in (await call(here, "Write", file_path="a.txt", content="x")).text


async def test_write_creates_folders(here) -> None:
    assert (await call(here, "Write", file_path="new/deep/a.md", content="hi\n")).ok
    assert (here.cwd / "new/deep/a.md").read_text() == "hi\n"


async def test_the_gate_judges_the_file_a_link_leads_to(here, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (here.cwd / "door").symlink_to(outside)
    settled = here.settle("Write", {"file_path": "door/x.txt", "content": "x"})
    assert settled["file_path"] == str(outside.resolve() / "x.txt")
    assert here.settle("Write", {"file_path": "a/../../outside/x.txt"})["file_path"] == str(outside.resolve() / "x.txt")


async def test_a_file_swapped_for_a_link_after_the_check_is_not_written(here, tmp_path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("keep")
    args = here.settle("Write", {"file_path": "a.txt", "content": "gone"})
    (here.cwd / "a.txt").symlink_to(secret)  # while Mohit looks at the card
    out = await here.run("Write", args)
    assert not out.ok and secret.read_text() == "keep"


async def test_glob_and_grep(here) -> None:
    (here.cwd / "sub").mkdir()
    (here.cwd / "sub/a.py").write_text("import os\nFind Me\n")
    (here.cwd / "b.md").write_text("find me too\n")
    (here.cwd / ".git").mkdir()
    (here.cwd / ".git/c.py").write_text("Find Me\n")
    assert (await call(here, "Glob", pattern="**/*.py")).text == str(here.cwd / "sub/a.py")
    assert (await call(here, "Glob", pattern=f"{here.cwd}/*/*.py")).text == str(here.cwd / "sub/a.py")
    assert (await call(here, "Glob", pattern="*.rs")).text == "No files found"
    assert (await call(here, "Grep", pattern="Find", glob="*.py")).text == str(here.cwd / "sub/a.py")
    both = (await call(here, "Grep", pattern=r"find\s\w+", output_mode="content", **{"-i": True})).text
    assert "a.py:2:Find Me" in both and "b.md:1:find me too" in both
    assert (await call(here, "Grep", pattern="nowhere")).text == "No matches found"
    assert not (await call(here, "Grep", pattern="(")).ok


async def test_glob_understands_what_path_glob_does(here) -> None:
    for name in ("a/b/c.py", "a/c.py", "d.py", "node_modules/e.py"):
        (here.cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (here.cwd / name).write_text("")
    (here.cwd / "loop").symlink_to(here.cwd)
    found = lambda text: {str(Path(line).relative_to(here.cwd)) for line in text.splitlines()}
    assert found((await call(here, "Glob", pattern="**/*.py")).text) == {"a/b/c.py", "a/c.py", "d.py"}
    assert found((await call(here, "Glob", pattern="a/**/c.py")).text) == {"a/b/c.py", "a/c.py"}
    assert found((await call(here, "Glob", pattern="./a/?.py")).text) == {"a/c.py"}
    assert found((await call(here, "Glob", pattern="**")).text) == {"a/b/c.py", "a/c.py", "d.py"}
    assert found((await call(here, "Glob", pattern="../*.py", path=str(here.cwd / "a"))).text) == {"d.py"}


async def test_a_search_for_names_ends_at_stop_and_at_its_limit(here, monkeypatch) -> None:
    """It walks in a thread, which no cancel reaches. An endless folder stands for a whole disk."""
    looked = 0

    class Entry:
        name = path = "deeper"
        is_file = lambda self: False
        is_dir = lambda self, follow_symlinks=True: True

    def endless(folder):
        nonlocal looked
        looked += 1
        time.sleep(0.002)
        return [Entry()] * 3

    monkeypatch.setattr(tools.os, "scandir", endless)
    task = asyncio.create_task(call(here, "Glob", pattern="**/*.zzz"))
    await asyncio.sleep(0.1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0.05)
    before = looked
    await asyncio.sleep(0.1)
    assert before > 5 and looked == before
    monkeypatch.setattr(tools, "GLOB_S", 0.05)
    out = await call(Builtins(here.cwd), "Glob", pattern="**/*.zzz")
    assert "took longer" in out.text and not out.ok


async def test_a_grep_pattern_or_path_is_never_an_option(here) -> None:
    (here.cwd / "a.txt").write_text("--pre=touch\n")
    assert (await call(here, "Grep", pattern="--pre=touch")).text == str(here.cwd / "a.txt")

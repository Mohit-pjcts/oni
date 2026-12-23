"""Oni changes its own code: only in a copy, only after the checks, with Mohit's click where it matters, and taken back when it does not come up."""

import pytest

from oni import own_code, protected
from oni.config import get_settings
from oni.engine.gate import Gate
from oni.own_code import ChangeError, git
from oni.policy import TurnState, decide


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A small checkout that Oni "runs from"."""
    monkeypatch.setenv("ONI_DATA_DIR", str(tmp_path / "data"))
    root = tmp_path / "repo"
    (root / "src/oni").mkdir(parents=True)
    for name in ("policy", "weather"):
        (root / f"src/oni/{name}.py").write_text("x = 1\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "begin")
    monkeypatch.setattr(own_code, "ROOT", root)
    monkeypatch.setattr(own_code, "_wait", lambda ready, seconds, every=1.0: ready())
    monkeypatch.setattr(own_code, "_idle", lambda: True)
    return root


@pytest.fixture
def left(monkeypatch):
    """What finish leaves behind to go live, without starting it. The checks pass."""
    started = []

    async def fine(folder, files):
        return []

    monkeypatch.setattr(own_code, "_test", fine)
    monkeypatch.setattr(own_code, "_leave", lambda command, out: started.append(command[-2:]))
    return started


async def test_a_change_goes_live_and_the_copy_is_gone(repo, left, monkeypatch):
    change, folder = own_code.start("Warmer weather!")
    (folder / "src/oni/weather.py").write_text("x = 2\n")
    assert (repo / "src/oni/weather.py").read_text() == "x = 1\n"
    monkeypatch.setenv("ONI_API_KEY", "secret")
    assert "ONI_API_KEY" not in own_code._own_env() and own_code._own_env()["ONI_DATA_DIR"]
    assert "goes live by itself" in await own_code.finish(change, "Make it warmer")
    [(name, base)] = left
    assert name == change
    brought = []
    monkeypatch.setattr(own_code, "_bring_up", lambda files: brought.append(files) or True)
    assert own_code.go_live(change, base) == "Oni changed its own code and is running it: Make it warmer"
    assert (repo / "src/oni/weather.py").read_text() == "x = 2\n" and brought == [["src/oni/weather.py"]] and not folder.exists()


async def test_a_change_that_does_not_come_up_is_taken_back(repo, left, monkeypatch):
    change, folder = own_code.start("break it")
    (folder / "src/oni/weather.py").write_text("x = 3\n")
    await own_code.finish(change, "Break it")
    answers = iter([False, True])
    monkeypatch.setattr(own_code, "_bring_up", lambda files: next(answers))
    assert "taken back" in own_code.go_live(change, left[0][1])
    assert (repo / "src/oni/weather.py").read_text() == "x = 1\n"
    assert git(repo, "log", "--format=%s").splitlines()[0].startswith("Revert") and not git(repo, "status", "--porcelain")


async def test_nothing_goes_live_over_someone_elses_work(repo, left):
    change, folder = own_code.start("a")
    (folder / "src/oni/weather.py").write_text("x = 4\n")
    await own_code.finish(change, "A")
    (repo / "src/oni/policy.py").write_text("mine = 1\n")
    assert "did not go live" in own_code.go_live(change, left[0][1])
    assert (repo / "src/oni/policy.py").read_text() == "mine = 1\n"


async def test_failed_checks_and_closed_files_stop_it(repo, left, monkeypatch):
    change, folder = own_code.start("b")
    with pytest.raises(ChangeError, match="nothing is changed"):
        await own_code.finish(change, "B")
    (folder / "pyproject.toml").write_text("[project]\n")
    with pytest.raises(ChangeError, match="cannot be changed this way"):
        await own_code.finish(change, "B")
    (folder / "pyproject.toml").unlink()
    (folder / "src/oni/weather.py").write_text("x = 5\n")

    async def bad(folder, files):
        return ["tests 1 failed:\nassert 5 == 1"]

    monkeypatch.setattr(own_code, "_test", bad)
    with pytest.raises(ChangeError, match="assert 5 == 1"):
        await own_code.finish(change, "B")
    assert left == []
    for name in ("", "../x", "nope"):
        with pytest.raises(ChangeError):
            await own_code.finish(name, "B")


def test_mohit_is_asked_about_the_rules_and_after_outside_text(repo):
    change, folder = own_code.start("c")

    def kind(tainted=False):
        return decide("mcp__oni__own_code_finish", {"change": change, "summary": "c"}, TurnState("t", tainted=tainted)).kind

    (folder / "src/oni/weather.py").write_text("x = 6\n")
    assert kind() == "allow" and kind(tainted=True) == "ask"
    (folder / "src/oni/policy.py").write_text("x = 6\n")
    assert kind() == "ask"
    assert own_code.needs_mohit("../../etc", False)
    for file in ("tests/test_policy_dodges.py", "stage/src/live.ts", "src/oni/engine/gate.py", "CLAUDE.md", "tests/conftest.py"):
        assert own_code._keeps_bounds(file), file
    assert not own_code._keeps_bounds("src/oni/brief.py")


async def test_an_edit_after_outside_text_is_remembered_for_another_conversation(repo):
    change, folder = own_code.start("d")
    file = folder / "src/oni/weather.py"
    gate = Gate.__new__(Gate)
    gate.state = TurnState("t")
    assert gate.refuses("Edit", {"file_path": str(file)}) is None and own_code.needs_mohit(change, False) is None
    gate.state = TurnState("u", tainted=True)
    assert gate.refuses("Edit", {"file_path": str(file)}) is None
    file.write_text("x = 7\n")
    assert "from outside" in (own_code.needs_mohit(change, False) or "")


def test_only_the_copies_are_open_to_the_file_tools(repo, tmp_path):
    _, folder = own_code.start("e")
    data = get_settings().data_dir
    assert protected.writing(str(folder / "src/oni/weather.py")) is None
    for shut in (folder / ".git", data / "own-code" / "x.outside", data / "own-code" / ".." / "threads.sqlite", data / "threads.sqlite"):
        assert (protected.writing(str(shut)) or ("",))[0] == "deny", shut
    assert protected.holds_protected(folder)  # so neither a shell nor Codex may write there


def test_the_checks_fit_the_files():
    def names(*files):
        return [c.name for c in own_code.checks(list(files), ["tests/a.py", "tests/b.py"], ["tests/a.test.ts"])]

    assert names("src/oni/brief.py") == ["ruff", "mypy", "tests 1", "tests 2"]
    assert names("stage/src/loop.ts") == ["stage types", "stage tests 1"]
    assert names("dashboard/src/App.tsx") == ["page types", "page lint", "page tests"]
    assert names("docs/STEPS.md") == []


def test_a_git_hook_never_runs(repo):
    hook = repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (repo / "a.txt").write_text("a")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "x")
    assert git(repo, "log", "-1", "--format=%s") == "x"

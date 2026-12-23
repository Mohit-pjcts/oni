"""What starts and ends with Oni (oni.family)."""

import os
import subprocess
import sys
import time

import pytest

from oni import family
from oni.config import get_settings


def gone(proc, seconds=5.0) -> bool:
    try:
        proc.wait(seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        return False
    return True


def test_a_child_ends_when_its_oni_is_killed():
    oni = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    child = subprocess.Popen([sys.executable, "-c", "import time; from oni.family import end_with_parent; end_with_parent(0.05); time.sleep(60)"],
                             env=os.environ | {family.PARENT: str(oni.pid)})
    time.sleep(0.3)
    assert child.poll() is None
    oni.kill()
    oni.wait()
    assert gone(child)


def test_started_by_hand_nothing_is_watched(monkeypatch):
    monkeypatch.delenv(family.PARENT, raising=False)
    monkeypatch.setattr(family.threading, "Thread", lambda **_: pytest.fail("watched"))
    family.end_with_parent()


def test_a_member_is_brought_back_but_not_for_ever():
    starts = []
    m = family.Member("x", lambda: False, lambda: starts.append(1))
    for now in range(10):
        m.look(now)
    assert len(starts) == family.TRIES
    m.look(family.PAUSE_SECONDS + 10)
    assert len(starts) == family.TRIES + 1
    family.Member("y", lambda: True, lambda: pytest.fail("it runs")).look(0)


def test_only_mohits_own_oni_brings_up_stage(monkeypatch, tmp_path):
    settings = get_settings()
    object.__setattr__(settings, "data_dir", tmp_path)
    assert [m.name for m in family.Family(settings).members] == ["oni-tools"]
    object.__setattr__(settings, "data_dir", family.Path.home() / ".oni")
    assert [m.name for m in family.Family(settings).members] == ["oni-tools", "Stage"]


def test_the_family_starts_with_oni_and_stops_with_it(monkeypatch, tmp_path):
    settings = get_settings()
    object.__setattr__(settings, "data_dir", tmp_path)
    for name in (family.PARENT, "ONI_URL"):
        monkeypatch.setenv(name, "")
    fam = family.Family(settings)

    def start():
        fam.tools = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

    fam.members = [family.Member("oni-tools", lambda: fam.tools is not None, start)]
    with fam:
        until = time.monotonic() + 5
        while fam.tools is None and time.monotonic() < until:
            time.sleep(0.02)
        assert fam.tools.poll() is None and os.environ[family.PARENT] == str(os.getpid())
    assert gone(fam.tools)

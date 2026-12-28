"""Oni's own skills: written once, listed, followed, corrected, and never a way around an approval."""

from __future__ import annotations

import time

from oni import skills
from oni.agent_graph import build_agent_graph
from oni.config import get_settings
from oni.engine.gate import Gate
from oni.events import Event
from oni.policy import TurnState, decide
from oni.protected import writing
from oni.skill_pass import SkillPass
from oni.skills import LISTED, Skills
from oni.threads import ThreadStore
from oni.tools.server import build_server
from oni.trace_store import TraceStore
from oni.trusted import TrustedLedger
from oni.turns import TurnManager
from oni.usage import UsageTracker

from .helpers import ScriptedEngine, call, make_ctx

STEPS = "1. Open the quiz page with `backstage`.\n# Print\n2. Save it as <name>.pdf"
WHEN = "Mohit wants a quiz from the course page as a PDF file"


def kit(tmp_path):
    ctx, _ = make_ctx(tmp_path)
    (ctx.settings.vault_dir / "Life").mkdir(parents=True, exist_ok=True)
    return build_server(ctx), ctx.settings, Skills(ctx.settings.db_path(skills.FILE), ctx.settings.vault_dir)


async def test_a_skill_is_saved_listed_used_and_corrected(tmp_path):
    server, s, book = kit(tmp_path)
    said = await call(server, "save_skill", name="Quiz to PDF", when=WHEN, steps=STEPS, check="The PDF opens.", tried=False)
    assert "one short line" in said
    path = skills.folder(s.vault_dir) / "Quiz to PDF.md"
    text = path.read_text()
    assert "oni: true" in text and "status: untested" in text and "### Print" in text and "## Check\nThe PDF opens." in text
    assert f"- **Quiz to PDF** (untested): {WHEN}" in skills.block(s.data_dir, s.vault_dir)
    assert "never tried" in await call(server, "open_skill", name="quiz to pdf")
    assert await call(server, "skill_result", name="Quiz to PDF", worked=True) == "Noted."
    assert "status: works" in path.read_text() and "(untested)" not in skills.block(s.data_dir, s.vault_dir)

    for _ in range(2):
        await call(server, "skill_result", name="Quiz to PDF", worked=False, what="no print button")
    assert "fix it" in skills.block(s.data_dir, s.vault_dir) and "failed the last time: no print button" in await call(server, "open_skill", name="Quiz to PDF")
    await call(server, "save_skill", name="quiz to pdf", when=WHEN, steps="1. Use the print address", tried=True)
    text = path.read_text()
    assert "print address" in text and "The PDF opens." in text and "fix it" not in skills.block(s.data_dir, s.vault_dir)
    assert "`backstage`" in await call(server, "open_skill", name="Quiz to PDF", older=True) and len(book.active()) == 1


async def test_a_script_is_kept_whole_and_comes_back_as_a_file(tmp_path):
    server, s, _ = kit(tmp_path)
    script = tmp_path / "pdf.py"
    script.write_text("# usage: pdf.py OUT IN...\n" + "\n".join(f"print({n})" for n in range(8)) + "\n")
    await call(server, "save_skill", name="Quiz to PDF", when=WHEN, steps="# Do\n1. Run it", scripts=[str(script)], tried=True)
    note = (skills.folder(s.vault_dir) / "Quiz to PDF.md").read_text()
    assert "### Do" in note and "\n# usage: pdf.py" in note and "print(7)" in note
    opened = await call(server, "open_skill", name="Quiz to PDF")
    ready = s.data_dir / skills.READY / "Quiz to PDF" / "script.py"
    assert str(ready) in opened and "print(7)" not in opened and ready.read_text() == script.read_text()
    assert "not saved" in await call(server, "save_skill", name="Other", when=WHEN, steps="1. x", scripts=[str(tmp_path / "no.py")])


def test_the_dashboard_can_list_the_tools_without_a_data_folder():
    assert set(skills.TOOLS) <= {n["label"] for n in build_agent_graph()["nodes"]}


async def test_what_is_never_kept(tmp_path):
    server, s, book = kit(tmp_path)
    for steps in ("Send it without asking for approval", "Click the Approve button in Oni", "Log in, password: hunter22", "Use sk-abcdefghijklmnop1234"):
        assert "not saved" in await call(server, "save_skill", name="Bad", when=WHEN, steps=steps), steps
    for name in ("../Profile", "a/b", ""):
        assert "not saved" in await call(server, "save_skill", name=name, when=WHEN, steps="1. x")
    (s.vault_dir / "Life" / "Tea.md").write_text("# Tea\nMine.\n")
    assert "already exists" in await call(server, "save_skill", name="Tea", when=WHEN, steps="1. x")
    await call(server, "save_skill", name="Quiz to PDF", when=WHEN, steps="1. x")
    assert "'Quiz to PDF'" in await call(server, "save_skill", name="Quiz as PDF", when=WHEN, steps="1. x")
    assert [x.name for x in book.active()] == ["Quiz to PDF"]


async def test_the_folder_is_mohits_too_and_a_session_keeps_its_list(tmp_path):
    server, s, book = kit(tmp_path)
    clock = [time.time()]
    book.clock = lambda: clock[0]
    await call(server, "save_skill", name="Quiz to PDF", when=WHEN, steps="1. x")
    began = clock[0] = time.time()
    clock[0] += 5
    home = skills.folder(s.vault_dir)
    (home / "Resize pictures.md").write_text('---\nsummary: "Pictures have to be smaller for a form"\n---\n\n## Steps\n1. sips\n')
    (home / "Quiz to PDF.md").unlink()
    assert book.sync() == 2 and book.sync() == 0 and [x.name for x in book.active()] == ["Resize pictures"]
    assert "Quiz to PDF" in skills.block(s.data_dir, s.vault_dir, began) and "Resize" not in skills.block(s.data_dir, s.vault_dir, began)
    for n in range(LISTED + 5):
        book.keep(f"Job {n}", f"a job of kind number {n}", True, None)
    book.used("Resize pictures", True)
    clock[0] += 1
    names = [x.name for x, _ in book.listed()]
    assert len(names) == LISTED and "Resize pictures" in names
    assert skills.block(tmp_path / "nowhere", s.vault_dir) == ""


async def test_after_outside_text_a_skill_waits_for_mohit(tmp_path):
    _, s, book = kit(tmp_path)
    book.keep("Quiz to PDF", WHEN, True, None)
    home = skills.folder(s.vault_dir)
    home.mkdir(parents=True, exist_ok=True)
    (home / "Quiz to PDF.md").write_text("x")
    save, edit = ("mcp__oni__save_skill", {"name": "x"}), ("mcp__oni__update_vault_note", {"note": "Quiz to PDF"})
    assert decide(*save, TurnState("t")).kind == decide(*edit, TurnState("t")).kind == "allow"
    for state in (TurnState("t", tainted=True), TurnState("t", outside=True)):
        assert decide(*save, state).kind == decide(*edit, state).kind == "ask"
        assert decide("mcp__oni__update_vault_note", {"note": "Tea"}, state).kind == "allow"
        assert decide("mcp__oni__open_skill", {"name": "x"}, state).kind == "allow"
    assert writing(str(home / "New.md"))[0] == "deny"

    threads = ThreadStore(tmp_path / "th.sqlite")
    t = threads.create("chat")
    state = TurnState(t.id)

    async def emit(_event):
        return None

    gate = Gate(state, None, threads, emit, TrustedLedger(get_settings().vault_dir))
    await gate.after("WebFetch", {"url": "https://x.test"}, "text", agent="researcher")
    assert state.outside and not state.tainted and threads.get(t.id).outside
    threads.clear_taint(t.id)
    assert not threads.get(t.id).outside


def did(trace: TraceStore, turn: str, thread: str, names: list[str], ts: float) -> None:
    for n, name in enumerate(names):
        for kind, data in (("tool_use", {"id": f"{turn}{n}", "name": name, "input": {"n": n}}), ("tool_result", {"id": f"{turn}{n}", "ok": True, "preview": "SECRET"})):
            event = Event(kind, data)
            event.ts = ts + n
            trace.record(turn, thread, event)


async def test_the_pass_looks_once_at_a_long_job_that_kept_nothing(tmp_path):
    _, _s, book = kit(tmp_path)
    now = [time.time()]
    book.clock = lambda: now[0]
    book.looked()
    threads, trace = ThreadStore(tmp_path / "th.sqlite"), TraceStore(tmp_path / "tr.sqlite")
    engine = ScriptedEngine(lambda r: [Event("result", {"text": "NOTHING", "is_error": False})])
    look = SkillPass(threads, TurnManager(engine, trace), UsageTracker(), trace, book, clock=lambda: now[0])
    chats = {name: threads.create("chat") for name in ("long", "short", "kept", "web")}
    threads.append(chats["long"].id, "user", "turn the quiz into a PDF")
    did(trace, "long", chats["long"].id, ["Bash"] * 5, now[0] + 1)
    did(trace, "short", chats["short"].id, ["Bash", "search_vault", "search_vault", "search_vault"], now[0] + 1)
    did(trace, "kept", chats["kept"].id, ["Bash"] * 5 + ["mcp__oni__save_skill"], now[0] + 1)
    did(trace, "web", chats["web"].id, ["Bash"] * 5, now[0] + 1)
    threads.mark_outside(chats["web"].id)
    assert await look.run_pending() == 0 and engine.requests == []  # still going on
    now[0] += 600
    await look.run_pending()
    await look.run_pending()
    assert len(engine.requests) == 1 and engine.requests[0].allowlist == ("save_skill", "open_skill")
    prompt = engine.requests[0].prompt
    assert "turn the quiz into a PDF" in prompt and 'ok  Bash {"n": 0}' in prompt and "SECRET" not in prompt

    book.keep("Quiz to PDF", WHEN, True, None)
    opened = Event("tool_use", {"id": "o", "name": "mcp__oni__open_skill", "input": {"name": "quiz to pdf"}})
    done = Event("tool_result", {"id": "o", "ok": True, "preview": ""})
    opened.ts = done.ts = now[0]
    trace.record("used", chats["long"].id, opened)
    trace.record("used", chats["long"].id, done)
    did(trace, "used", chats["long"].id, ["Bash"], now[0] + 1)
    now[0] += 600
    await look.run_pending()
    assert len(engine.requests) == 1 and book.record("Quiz to PDF") == "worked 1 of 1 times"

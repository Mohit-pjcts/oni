"""The dashboard's live graphs: the Vault graph, the agent topology, and the live event feed."""

import asyncio
from pathlib import Path

from oni.activity import live_view, result_text, vault_touch, worked
from oni.agent_graph import build_agent_graph
from oni.events import Event
from oni.server import create_app
from oni.turns import TurnManager
from oni.vault import Vault
from oni.vault.embed import NullEmbedder
from oni.vault_graph import VaultGraph

from .helpers import TAILNET, FakeEngine, client


def _vault(tmp_path: Path) -> Vault:
    (tmp_path / "Projects").mkdir()
    (tmp_path / "Alpha.md").write_text("see [[Beta]] and [[Projects/Gamma|the gamma]] and [[Beta#Heading]] and [[Nowhere]]")
    (tmp_path / "Beta.md").write_text("back to [[Alpha]] and ![[Gamma]]")
    (tmp_path / "Projects" / "Gamma.md").write_text("no links")
    (tmp_path / "Lonely.md").write_text("nothing")
    (tmp_path / "_trash").mkdir()
    (tmp_path / "_trash" / "Old.md").write_text("[[Alpha]]")
    return Vault(tmp_path, embedder=NullEmbedder())


def test_vault_graph_resolves_aliases_headings_and_embeds_and_drops_dangling_links(tmp_path):
    vg = VaultGraph(_vault(tmp_path))
    g = vg.get()
    ids = [n["id"] for n in g["nodes"]]
    assert g["root"] == str(tmp_path)
    assert ids == ["Alpha.md", "Beta.md", "Lonely.md", "Projects/Gamma.md"]  # _trash is reserved: not shown
    pairs = {tuple(sorted((ids[a], ids[b]))) for a, b in g["links"]}
    # Alpha-Beta once even though linked 3 times and back; Alpha-Gamma by path; Beta-Gamma by embed; Nowhere dropped
    assert pairs == {("Alpha.md", "Beta.md"), ("Alpha.md", "Projects/Gamma.md"), ("Beta.md", "Projects/Gamma.md")}
    degrees = {n["id"]: n["degree"] for n in g["nodes"]}
    assert degrees == {"Alpha.md": 2, "Beta.md": 2, "Lonely.md": 0, "Projects/Gamma.md": 2}
    assert {n["id"]: n["size"] for n in g["nodes"]}["Projects/Gamma.md"] == len("no links")
    assert {n["id"]: n["folder"] for n in g["nodes"]}["Projects/Gamma.md"] == "Projects"


def test_vault_graph_is_cached_until_a_note_changes(tmp_path):
    vg = VaultGraph(_vault(tmp_path))
    first = vg.get()
    assert vg.get() is first  # same object: nothing re-read
    (tmp_path / "Delta.md").write_text("[[Alpha]]")
    second = vg.get()
    assert second is not first and second["version"] != first["version"] and len(second["nodes"]) == 5


def test_vault_touch_reads_what_the_tools_already_return(tmp_path):
    search = "Cite these paths when you use them.\n- Courses/COMP9110.md › Late policy: …24 hours…\n- People/Elisa.md (related passage): …x…\n- Inbox.md: …y…"
    assert vault_touch("mcp__oni__search_vault", {"query": "q"}, search, tmp_path) == {
        "kind": "search", "paths": ["Courses/COMP9110.md", "People/Elisa.md", "Inbox.md"]}
    assert vault_touch("mcp__oni__search_vault", {}, "No notes found matching 'x'.", tmp_path) is None
    assert vault_touch("mcp__oni__read_vault_note", {"note": "x"}, "[Courses/COMP9110.md]\n\n---\nbody", tmp_path) == {
        "kind": "read", "paths": ["Courses/COMP9110.md"]}
    assert vault_touch("mcp__oni__read_vault_note", {}, "Error: no note 'x' found in the vault.", tmp_path) is None
    assert vault_touch("Read", {"file_path": str(tmp_path / "Notes" / "A.md")}, "", tmp_path) == {"kind": "read", "paths": ["Notes/A.md"]}
    assert vault_touch("Edit", {"file_path": str(tmp_path / "A.md")}, "", tmp_path)["kind"] == "write"
    assert vault_touch("Read", {"file_path": "/etc/hosts"}, "", tmp_path) is None  # outside the Vault
    assert vault_touch("Read", {"file_path": str(tmp_path / "pic.png")}, "", tmp_path) is None  # not a note
    assert vault_touch("mcp__oni__notify_me", {}, "sent", tmp_path) is None


def test_result_text_handles_every_shape_an_engine_reports():
    assert result_text("plain") == "plain"
    assert result_text([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]) == "a\nb"
    assert result_text({"content": [{"type": "text", "text": "wrapped"}]}) == "wrapped"
    assert result_text(None) == ""


def test_result_text_unwraps_the_json_envelope_oni_tools_really_returns(tmp_path):
    import json

    search = "Cite these paths when you use them.\n- Courses/COMP9110.md › Late policy: …24 hours…\n- Inbox.md: …y…"
    wrapped = [{"type": "text", "text": json.dumps({"result": search})}]  # what the SDK hands the engine for a tool result
    assert result_text(wrapped) == search
    assert vault_touch("mcp__oni__search_vault", {}, result_text(wrapped), tmp_path) == {"kind": "search", "paths": ["Courses/COMP9110.md", "Inbox.md"]}
    read = [{"type": "text", "text": json.dumps({"result": "[Courses/COMP9110.md]\n\nbody"})}]
    assert vault_touch("mcp__oni__read_vault_note", {}, result_text(read), tmp_path) == {"kind": "read", "paths": ["Courses/COMP9110.md"]}
    assert result_text('{"result": 5}') == '{"result": 5}'  # not a string result: left alone
    assert result_text('{"result": broken') == '{"result": broken'


def test_live_view_drops_tool_contents_and_unneeded_events():
    secret = {"command": "cat ~/secret", "subagent_type": "researcher"}
    v = live_view("tool_use", {"id": "1", "name": "Task", "input": secret, "agent": None})
    assert v == {"id": "1", "name": "Task", "agent": None, "subagent": "researcher"}
    assert "secret" not in str(v)
    assert live_view("tool_result", {"id": "1", "ok": True, "preview": "SECRET OUTPUT"}) == {"id": "1", "ok": True}
    assert live_view("thinking", {"text": "x"}) is None and live_view("text", {"text": "x"}) is None
    assert live_view("result", {"text": "answer", "is_error": False}) == {"ok": True}


def test_agent_graph_lists_every_real_tool_under_its_toolbox():
    g = build_agent_graph()
    ids = {n["id"]: n for n in g["nodes"]}
    assert ids["oni"]["kind"] == "supervisor" and ids["researcher"]["kind"] == "subagent"
    assert ids["mcp__oni__search_vault"]["group"] == "vault" and ids["mcp__oni__read_vault_note"]["kind"] == "tool"
    assert ids["Bash"]["group"] == "builtin" and ids["researcher:WebSearch"]["tool_name"] == "WebSearch"
    assert sum(n["kind"] == "tool" for n in g["nodes"]) > 80
    assert all(a in ids and b in ids for a, b in g["links"])  # no dangling edge


async def test_turn_manager_broadcasts_every_thread_to_watchers():
    class Eng(FakeEngine):
        async def run_turn(self, request):
            yield Event("turn_started", {})
            yield Event("tool_use", {"id": "a", "name": "Bash", "input": {}})
            yield Event("result", {"text": "ok", "is_error": False})

    mgr = TurnManager(Eng())
    q = mgr.watch()
    from oni.engine.base import TurnRequest
    run = mgr.start(TurnRequest("th", "hi"))
    await run.task
    seen = [(await q.get())[1].type for _ in range(3)]
    assert seen == ["turn_started", "tool_use", "result"]
    mgr.unwatch(q)
    mgr.start(TurnRequest("th2", "again"))  # no watcher: must not raise or block
    await asyncio.sleep(0.05)


async def test_graph_endpoints_serve_loopback_only(tmp_path):
    app = create_app(engine=FakeEngine(), schedule_jobs=False)
    async with client(app) as c:
        r = await c.get("/agents/graph")
        assert r.status_code == 200 and r.json()["nodes"][0]["id"] == "oni"
        r = await c.get("/vault/graph")
        assert r.status_code == 200 and {"version", "nodes", "links"} <= set(r.json())
    async with client(app, TAILNET) as c:
        assert (await c.get("/vault/graph")).status_code == 403  # a tailnet Host header
        assert (await c.get("/agents/graph")).status_code == 403
        assert (await c.get("/live")).status_code == 403


def test_a_tool_that_answers_with_an_error_did_not_work():
    send = "mcp__oni__send_imessage"
    said = "Error: Messages got an error: Can't get buddy"
    for shape in (said, '{"result":"' + said + '"}', '{"result":"' + said[:20] + "…", "[{'type': 'text', 'text': '" + said + "'}]"):
        assert not worked(send, True, shape), shape
    assert worked(send, True, '{"result":"Sent"}') and not worked(send, False, "Sent")
    assert worked("mcp__oni__read_vault_note", True, '{"result":"[Error Analysis.md]\\n\\nError: the gap between..."}')  # a note about errors
    assert worked("Bash", True, "Error: 0 found")  # a command's own words

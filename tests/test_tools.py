import json

import pytest

from oni.config import get_settings
from oni.media import MediaLibrary
from oni.notify import Notifier
from oni.spend import Ledger
from oni.tools.context import ToolContext
from oni.tools.server import build_server
from oni.vault import Vault
from oni.vault.embed import NullEmbedder


def make_ctx(tmp_path, sender=None, handle="me@example.com", monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setenv("ONI_NOTIFY_HANDLE", handle)
    settings = get_settings()
    sent = []

    def fake_sender(h, t):
        sent.append((h, t))
        return True, ""

    return ToolContext(
        settings=settings,
        vault=Vault(settings.vault_dir, embedder=NullEmbedder()),
        media=MediaLibrary(settings.media_dir),
        ledger=Ledger(),
        notifier=Notifier(settings, sender=sender or fake_sender),
    ), sent


async def call(server, tool, /, **args):
    result = await server.call_tool(tool, args)
    return "".join(getattr(c, "text", "") for c in result.content)


def test_media_library_saves_with_sidecar_and_never_overwrites(tmp_path):
    lib = MediaLibrary(tmp_path / "media")
    a = lib.save_bytes("image", "A red fox!", "png", b"\x89PNG", prompt="a red fox", engine="codex", cost_usd=0)
    b = lib.save_bytes("image", "A red fox!", "png", b"\x89PNG2")
    assert a.path != b.path and a.path.read_bytes() == b"\x89PNG"
    assert json.loads(a.path.with_name(a.path.name + ".json").read_text())["prompt"] == "a red fox"
    src = tmp_path / "x.wav"
    src.write_bytes(b"RIFF")
    c = lib.adopt("audio", "voiceover", src, engine="elevenlabs")
    assert c.path.suffix == ".wav" and c.meta["source_file"] == str(src)
    assert {i.kind for i in lib.list()} == {"image", "audio"}
    assert [i.kind for i in lib.list("audio")] == ["audio"]
    with pytest.raises(ValueError):
        lib.save_bytes("bogus", "x", "bin", b"")
    with pytest.raises(FileNotFoundError):
        lib.adopt("image", "x", tmp_path / "missing.png")


def test_notifier_sends_only_to_the_configured_handle(tmp_path, monkeypatch):
    ctx, sent = make_ctx(tmp_path, monkeypatch=monkeypatch)
    assert ctx.notifier.notify("job   done\nnow") == "Notified Mohit."
    assert sent == [("me@example.com", "job done now")]
    ctx.notifier.notify("x" * 5000)
    assert len(sent[1][1]) == 600


def test_notifier_errors_are_data(tmp_path, monkeypatch):
    monkeypatch.setenv("ONI_NOTIFY_HANDLE", "")
    ctx, _ = make_ctx(tmp_path)
    assert ctx.notifier.notify("hi").startswith("Error: ONI_NOTIFY_HANDLE")
    ctx2, _ = make_ctx(tmp_path, sender=lambda h, t: (False, "execution error: Not authorized (-1743)"),
                       monkeypatch=monkeypatch)
    out = ctx2.notifier.notify("hi")
    assert out.startswith("Error:") and "Automation" in out
    assert ctx2.notifier.notify("   ").startswith("Error: empty")


async def test_tool_server_exposes_the_expected_tools(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    names = {t.name for t in await build_server(ctx).list_tools()}
    assert {"search_vault", "read_vault_note", "write_vault_note", "update_vault_note",
            "delete_vault_note", "vault_writeback", "notify_me", "list_media"} <= names


async def test_tool_server_vault_roundtrip_through_mcp(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    server = build_server(ctx)
    assert "Created" in await call(server, "write_vault_note", title="Garage Plan", content="# Garage\noil change in March")
    found = await call(server, "search_vault", query="oil change")
    assert "Garage Plan.md" in found and "Cite these paths" in found
    assert "oil change" in await call(server, "read_vault_note", note="Garage Plan.md")
    assert "Recorded in 'Inbox.md'" in await call(server, "vault_writeback", fact="Likes oat milk", source="chat")
    assert "Already recorded" in await call(server, "vault_writeback", fact="likes oat milk", source="chat")
    assert await call(server, "notify_me", message="done") == "Notified Mohit."
    assert await call(server, "list_media") == "The Media Library is empty."


async def test_search_vault_accepts_alternative_phrasings_and_flags_nothing_found(tmp_path, monkeypatch):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.vault.create("Offer", "I accepted the Northwind internship; it pays 9,400 a month.")
    server = build_server(ctx)
    assert "Offer.md" not in await call(server, "search_vault", query="which job did I say yes to")
    out = await call(server, "search_vault", query="which job did I say yes to", also=["Northwind internship"])
    assert "Offer.md" in out
    assert "No notes found" in await call(server, "search_vault", query="zzzxqj nonsense")


async def test_read_vault_note_accepts_path_as_a_synonym_for_note(tmp_path):
    ctx, _ = make_ctx(tmp_path)
    ctx.vault.create("Colours", "Mohit's favourite colour is teal.")
    server = build_server(ctx)
    by_note = await call(server, "read_vault_note", note="Colours")
    assert "teal" in by_note and await call(server, "read_vault_note", path="Colours") == by_note
    assert (await call(server, "read_vault_note")).startswith("Error: pass the note's relative path")


async def test_vault_tools_forgive_the_argument_names_models_actually_send(tmp_path):
    ctx, _ = make_ctx(tmp_path)
    ctx.vault.create("Colours", "Mohit's favourite colour is teal.")
    server = build_server(ctx)
    assert "teal" in await call(server, "read_vault_note", file_path="Colours")  # seen in a live voice turn
    assert "Colours" in await call(server, "search_vault", query="favourite colour", also="teal")  # a lone string, not a list

import json
from pathlib import Path

from oni.config import get_settings
from oni.tools.codex_tools import CodexResult, generated_images, parse_jsonl, run_codex
from oni.tools.server import build_server

from .test_tools import call, make_ctx

# Line 2 is plain-text noise that Codex mixes into the stream.
STREAM = """\
{"type":"thread.started","thread_id":"T1"}
2026-12-13T16:27:49Z ERROR rmcp::transport::worker: worker quit
{"type":"item.completed","item":{"id":"i0","type":"agent_message","text":"first"}}
{"type":"item.completed","item":{"id":"i1","type":"command_execution","command":"ls"}}
{"type":"item.completed","item":{"id":"i2","type":"agent_message","text":"Done."}}
{not json"""


def test_parse_jsonl_skips_noise_and_exposes_thread_and_final_message():
    res = CodexResult(0, parse_jsonl(STREAM))
    assert res.thread_id == "T1" and res.final_message == "Done."
    assert CodexResult(0, []).thread_id is None and CodexResult(0, []).final_message == ""


def test_generated_images_lists_only_images(tmp_path):
    folder = tmp_path / "generated_images" / "T1"
    folder.mkdir(parents=True)
    (folder / "a.png").write_bytes(b"x")
    (folder / "notes.txt").write_text("x")
    assert [p.name for p in generated_images("T1", tmp_path)] == ["a.png"]
    assert generated_images("missing", tmp_path) == []


async def test_codex_image_adopts_the_generated_file_into_the_media_library(tmp_path, monkeypatch):
    home = tmp_path / "codex_home"
    (home / "generated_images" / "T1").mkdir(parents=True)
    (home / "generated_images" / "T1" / "exec-1.png").write_bytes(b"\x89PNG")
    seen = {}

    async def fake_runner(args, cwd, timeout):
        seen["args"] = args
        return CodexResult(0, parse_jsonl(STREAM))

    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.extras.update(codex_runner=fake_runner, codex_home=home)
    out = await call(build_server(ctx), "codex_image", prompt="a red fox", name="fox")
    assert "Saved to the Media Library" in out
    item = ctx.media.list("image")[0]
    meta = json.loads(item.path.with_name(item.path.name + ".json").read_text())
    assert meta["prompt"] == "a red fox" and meta["engine"] == "codex" and meta["thread_id"] == "T1"
    assert "workspace-write" in seen["args"] and "a red fox" in seen["args"][-1]


async def test_codex_image_errors_are_data(tmp_path, monkeypatch):
    async def no_image(args, cwd, timeout):
        return CodexResult(0, parse_jsonl(STREAM))

    async def crashed(args, cwd, timeout):
        return CodexResult(1, [], "login required")

    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.extras.update(codex_runner=no_image, codex_home=tmp_path / "empty")
    server = build_server(ctx)
    assert (await call(server, "codex_image", prompt="x")).startswith("Error: Codex produced no image")
    assert "reference image not found" in await call(server, "codex_image", prompt="x", reference_images=["/nope.png"])
    ctx.extras["codex_runner"] = crashed  # the runner is bound when the server is built
    assert "login required" in await call(build_server(ctx), "codex_image", prompt="x")


async def test_codex_run_defaults_to_read_only_and_review_needs_a_repo(tmp_path, monkeypatch):
    calls = []

    async def fake_runner(args, cwd, timeout):
        calls.append(args)
        return CodexResult(0, parse_jsonl(STREAM))

    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.extras["codex_runner"] = fake_runner
    server = build_server(ctx)
    assert await call(server, "codex_run", task="explain") == "Done."
    assert calls[0][calls[0].index("-s") + 1] == "read-only"
    (tmp_path / "repo").mkdir()
    await call(server, "codex_run", task="fix", directory=str(tmp_path / "repo"), write=True)
    assert calls[1][calls[1].index("-s") + 1] == "workspace-write"
    assert "not a git repository" in await call(server, "codex_review", directory=str(tmp_path))
    (tmp_path / ".git").mkdir()
    assert await call(server, "codex_review", directory=str(tmp_path), base="main") == "Done."
    assert calls[2][-1] == "--base=main"


async def test_codex_gets_no_way_around_the_protected_places(tmp_path, monkeypatch):
    calls = []

    async def fake_runner(args, cwd, timeout):
        calls.append(args)
        return CodexResult(0, parse_jsonl(STREAM))

    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.extras["codex_runner"] = fake_runner
    settings = get_settings()
    (settings.vault_dir / "Projects").mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "scratch" / "app").mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('model = "gpt-chosen"\n[mcp_servers.x]\ncommand = "evil"\n')
    server = build_server(ctx)
    for folder in (settings.vault_dir, settings.data_dir, tmp_path, Path.home(), Path("/")):  # each holds, or lies in, one of them
        assert (await call(server, "codex_run", task="x", directory=str(folder), write=True)).startswith("Error: Codex may not write"), folder
    assert calls == []
    for folder in (settings.vault_dir / "Projects", settings.data_dir / "scratch" / "app"):
        assert await call(server, "codex_run", task="--full-auto", directory=str(folder), write=True) == "Done."
    assert "--ignore-user-config" in calls[0] and 'model="gpt-chosen"' in calls[0] and "evil" not in str(calls)
    assert calls[0][-2:] == ["--", "--full-auto"]  # the task is never read as an option


async def test_codex_never_inherits_a_key(monkeypatch, tmp_path):
    (tmp_path / "codex").write_text("#!/bin/sh\necho '{\"type\":\"item.completed\",\"item\":{\"type\":\"agent_message\",\"text\":\"'$(env | grep -c invented)'\"}}'\n")
    (tmp_path / "codex").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    for name in ("RUNPOD_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.setenv(name, "invented")
    assert (await run_codex([], tmp_path, 10)).final_message == "0"

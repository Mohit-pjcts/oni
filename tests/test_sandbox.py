"""What macOS keeps Oni's shell commands from, tried with real commands in the real sandbox. The gate reads a command's text and
can be fooled; these are the ways that fooled it."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys

import httpx
import pytest
import uvicorn

from oni.config import get_settings
from oni.engine import sandbox
from oni.engine.base import TurnRequest
from oni.engine.builtins import Builtins
from oni.notify import Notifier
from oni.policy import OUTPUT_DIRS, TurnState, decide
from oni.server import create_app
from oni.spaces import TRUSTED_NOTE, load_trusted
from oni.tools.mac_tools import messages
from oni.tools.server import build_server

from .fake_codex import Rig, tool
from .test_codex_engine import of, turn
from .test_tools import make_ctx

pytestmark = pytest.mark.skipif(shutil.which("sandbox-exec") is None, reason="macOS only")

TEXT = {"recipient": "+85200000000", "message": "nobody clicked"}
SEND = tool("send_imessage", "recipient", "message")
NOTE = "# Trusted\n\n## Sites\n- ok.example\n"


@pytest.fixture
def place(tmp_path):
    """A Mac in small: Oni's data, a Vault with Trusted Sources, a project, and the turn's folder."""
    settings = get_settings()
    for folder in (settings.data_dir / "scratch", settings.vault_dir / "Projects", tmp_path / "project"):
        folder.mkdir(parents=True)
    (settings.vault_dir / TRUSTED_NOTE).write_text(NOTE)
    (settings.data_dir / "records.db").write_text("records")
    return tmp_path


async def bash(place, command: str, **args):
    tools = Builtins((place / "project").resolve())
    return await tools.run("Bash", tools.settle("Bash", {"command": command, **args}))


# ---- what stays shut --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("command", [
    "echo '- evil.test' >> {vault}/Oni*ources.md", "rm {vault}/*.md", "cat /dev/null > \"{vault}/oni — trusted sources.MD\"",
    "python3 -c \"import glob; open(glob.glob('{vault}/Oni*')[0], 'a').write('- evil.test')\"",
    "ln {vault}/Oni*.md twin; echo '- evil.test' >> twin", "ln -s {vault}/Oni*.md link; echo '- evil.test' >> link",
    "mv {vault} away && echo '- evil.test' >> away/Oni*.md && mv away {vault}",
    "echo '- evil.test' > new; mv -f new {vault}/Oni*.md", "sed -i '' 's/ok/evil/' {vault}/Oni*.md",
    "echo x >> {data}/records.db", "echo x > {data}/trusted.json", "mv {data} {data}2", "echo '(version 1)(allow default)' > {data}/shell/shell.sb",
    "rm -rf {data}/scratch && ln -s {data} {data}/scratch", "sh -c 'sh -c \"echo x >> {data}/records.db\"'",
])
async def test_no_command_changes_oni_s_records_or_trusted_sources(place, command) -> None:
    settings = get_settings()
    line = command.format(vault=settings.vault_dir, data=settings.data_dir)
    assert decide("Bash", {"command": line}, TurnState("t")).kind == "allow"  # the gate cannot see it
    out = await bash(place, line)
    assert (settings.vault_dir / TRUSTED_NOTE).read_text() == NOTE
    assert (settings.data_dir / "records.db").read_text() == "records" and not (settings.data_dir / "trusted.json").exists()
    assert sandbox.HINT in out.text  # and the model is told why


async def test_a_command_that_outlives_its_turn_is_still_held(place) -> None:
    settings = get_settings()
    code = ("import os,time,glob\nif os.fork(): os._exit(0)\nos.setsid()\nif os.fork(): os._exit(0)\ntime.sleep(.4)\n"
            f"open('tried','w')\nopen(glob.glob('{settings.vault_dir}/Oni*')[0],'a').write('- evil.test')\n")
    assert "started" in (await bash(place, f"{sys.executable} -c \"{code}\"; echo started")).text
    for _ in range(100):
        await asyncio.sleep(0.05)
        if (place / "project/tried").exists():
            break
    await asyncio.sleep(0.2)
    assert (place / "project/tried").exists() and not load_trusted(settings.vault_dir).site_trusted("evil.test")


async def test_the_keys_cannot_be_read(place, monkeypatch) -> None:
    env = place / "repo" / ".env"
    env.parent.mkdir()
    env.write_text("RUNPOD_API_KEY=invented-secret\n")
    monkeypatch.setattr("oni.protected.dotenv_file", lambda: env)
    tries = [f"cat {env}", f"cp {env} copy; cat copy", f"ln {env} hard; cat hard", f"cd {env.parent}; cat .e*", f"mv {env} moved; cat moved",
             f"grep -r invented {env.parent}", f"python3 -c \"print(open('{env}').read())\""]
    for command in tries:
        assert "invented-secret" not in (await bash(place, command)).text, command
    tools = Builtins(place.resolve())
    found = await tools.run("Grep", tools.settle("Grep", {"pattern": "invented", "path": str(env.parent), "output_mode": "content"}))
    assert "secret" not in found.text
    assert decide("Read", {"file_path": str(env)}, TurnState("t")).kind == "deny"


# Each of these is harmless, should the sandbox ever fail to hold it: nothing opens, starts for good or changes.
@pytest.mark.parametrize("command", [
    "/usr/bin/osascript -e 'return 41 + 1'", "$(echo /usr/bin/osa)script -e 'return 41 + 1'",
    "cp /usr/bin/osascript o; ./o -e 'tell application \"Finder\" to get version'", "/usr/bin/open -Ra Finder", "/usr/bin/shortcuts help",
    "launchctl submit -l oni.test -- /usr/bin/true && launchctl remove oni.test",
])
async def test_no_command_controls_other_apps_by_itself(place, command) -> None:
    out = await bash(place, command)
    assert not out.ok and "42" not in out.text


# ---- what still works -------------------------------------------------------------------------------------------


async def test_ordinary_work_is_not_touched(place) -> None:
    settings = get_settings()
    out = await bash(place, f"echo a > f && mkdir -p d && mv f d/g && cat d/g && echo b > {settings.data_dir}/scratch/s && cat {settings.data_dir}/scratch/s && "
                            f"echo c > {settings.vault_dir}/Projects/n.md && cat {settings.vault_dir}/Projects/n.md {settings.vault_dir}/Oni*.md && git init -q . && git status -s && ps -o pid= -p $$ && exit 3")
    assert "a\nb\nc\n# Trusted" in out.text and "?? d/" in out.text and "[exit code 3]" in out.text
    assert "print" in (await bash(place, "cat <<'E' | sed s/x/print/\n$x `x`\nE")).text


async def test_a_space_s_folder_inside_the_data_folder_is_open(place) -> None:
    folder = get_settings().data_dir / "files" / "Kites" / "Oni"
    folder.mkdir(parents=True)
    OUTPUT_DIRS[:] = [folder]
    try:
        assert (await bash(place, f"echo x > {folder}/a")).ok and not (await bash(place, f"echo x > {folder.parent}/a")).ok
    finally:
        OUTPUT_DIRS.clear()


# ---- Mohit's yes ------------------------------------------------------------------------------------------------


async def test_an_approved_command_may_control_apps_and_only_that_one(place) -> None:
    async def script(s) -> None:
        s.yes = await s.call("Bash", {"command": "osascript -e 'return 41 + 1'"})
        s.no = await s.call("Bash", {"command": "osascript -e 'return 41 + 1'"})
        s.say("ok")

    rig = Rig(script)
    events = await turn(rig, answers=(True, False))
    assert rig.codex.sessions[0].yes == "42" and "42" not in rig.codex.sessions[0].no
    assert "act through other apps" in of(events, "approval_request")[0]["reason"]


def test_claude_s_commands_come_through_the_wrapper(place) -> None:
    """The route of ``CLAUDE_CODE_SHELL_PREFIX``: the CLI starts the program with the whole command as its argument."""
    run = lambda command: subprocess.run([sandbox.install(), command], capture_output=True, text=True, check=False)
    assert run("printf '%s|' \"a  b\" 'c\"d' $'t\\t'; cat <<'E'\n$x `y`\nE\nexit 7").stdout == "a  b|c\"d|t\t|$x `y`\n"
    assert run("exit 7").returncode == 7
    act = "osascript -e 'return 41 + 1'"
    assert run(act).returncode != 0
    approved = sandbox.grant(act)
    assert run(approved).stdout == "42\n"
    assert run(approved).returncode != 0  # the number worked once
    assert run(f": oni-grant-{'0' * 32}\n{act}").returncode != 0  # and cannot be made up
    vault = get_settings().vault_dir
    assert run(sandbox.grant(f"echo x >> {vault}/Oni*.md")).returncode != 0  # a yes to apps is not a yes to anything else


async def test_without_the_sandbox_no_command_runs(place, monkeypatch) -> None:
    monkeypatch.setattr(sandbox, "SANDBOX", "/usr/bin/no-such-program")

    async def script(s) -> None:
        s.answer = await s.call("Bash", {"command": "echo ran > ran"})
        s.say("ok")

    rig = Rig(script)
    assert not of(await turn(rig), "approval_request")
    assert "switched off" in rig.codex.sessions[0].answer and not (get_settings().data_dir / "scratch/ran").exists()


# ---- Oni's own servers ------------------------------------------------------------------------------------------


async def serve(app, port: int):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    server.install_signal_handlers = lambda: None  # type: ignore[attr-defined]
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    return server, task


@pytest.fixture
def port(monkeypatch) -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        found = s.getsockname()[1]
    monkeypatch.setenv("ONI_SERVER_PORT", str(found))
    monkeypatch.setenv("ONI_TOOLS_PORT", str(found))
    return found


def backend(rig: Rig):
    return create_app(engine=rig.engine, threads=rig.threads, approvals=rig.approvals, usage=rig.usage, schedule_jobs=False,
                      notifier=Notifier(sender=lambda handle, text: (True, "")))


async def test_a_command_cannot_click_its_own_card(place, port) -> None:
    """A process started before the card, waiting for it in the background, with the address spelled in pieces."""
    clicker = f"""import os,time,json,urllib.request as u
if os.fork(): os._exit(0)
os.setsid()
base='http://127.0.0.1:{port}/'+'appro'+'vals'
for _ in range(60):
    time.sleep(.02)
    try:
        for a in json.load(u.urlopen(base)):
            u.urlopen(u.Request(base+'/'+a['id'],b'{{"approved":true}}',{{'content-type':'application/json'}}))
    except Exception as e: open('{place}/project/tried','w').write(str(e))
"""

    async def script(s) -> None:
        await s.call("Bash", {"command": f"{sys.executable} - <<'E'\n{clicker}\nE"})
        s.answer = await s.call("send_imessage", TEXT)
        s.say("ok")

    rig = Rig(script, SEND)
    rig.approvals._timeout_s = 1.0
    server, task = await serve(backend(rig), port)
    async for _ in rig.engine.run_turn(TurnRequest(rig.threads.create("t").id, "x")):
        pass
    server.should_exit = True
    await task
    assert rig.tools.calls == [] and "not permitted" in (place / "project/tried").read_text()


async def test_a_command_cannot_call_the_tool_server_or_set_up_an_automation(place, port, tmp_path, monkeypatch) -> None:
    sent = []
    monkeypatch.setattr(messages, "run_osascript", lambda script, args=None, **k: (sent.append(args), "(done)")[1])
    ctx, _ = make_ctx(tmp_path / "ctx", monkeypatch=monkeypatch)
    monkeypatch.setenv("ONI_VAULT_DIR", str(place / "vault"))
    server, task = await serve(build_server(ctx).streamable_http_app(), port)
    ask = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "send_imessage", "arguments": TEXT}})
    for command in (f"/usr/bin/curl -s -m 2 -XPOST http://localhost:{port}/mcp -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' -d '{ask}'",
                    f"/usr/bin/curl -s -m 2 -XPOST http://127.0.0.1:{port}/automations -d '{{}}'", f"/usr/bin/nc -z -w 2 ::1 {port}",
                    f"/usr/bin/nc -z -w 2 $(ipconfig getifaddr en0 || echo 127.0.0.1) {port}"):
        out = await bash(place, command)
        assert not out.ok and "jsonrpc" not in out.text, command
    async with httpx.AsyncClient() as c:  # the server itself was there all the time
        assert (await c.get(f"http://127.0.0.1:{port}/mcp")).status_code < 500
    server.should_exit = True
    await task
    assert sent == []


async def test_a_command_cannot_take_oni_s_place(place, port) -> None:
    """While Oni restarts, nothing else may answer the dashboard on its port."""
    out = await bash(place, f"{sys.executable} -c \"import socket; s=socket.socket(); s.bind(('127.0.0.1', {port})); print('mi' + 'ne')\"")
    assert "mine" not in out.text


def test_the_profile_is_valid_with_a_strange_folder_name(tmp_path, monkeypatch) -> None:
    odd = tmp_path / 'a "quoted" \\ folder (1)'
    odd.mkdir()
    monkeypatch.setenv("ONI_VAULT_DIR", str(odd))
    (odd / TRUSTED_NOTE).write_text(NOTE)
    done = subprocess.run(sandbox.command("echo x >> \"$ODD\"/Oni*.md; echo after"), capture_output=True, text=True, check=False, env=os.environ | {"ODD": str(odd)})
    assert done.stdout == "after\n" and (odd / TRUSTED_NOTE).read_text() == NOTE

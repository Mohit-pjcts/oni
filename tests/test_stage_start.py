import json
import os

import httpx
import pytest

from oni.tools import stage_start, stage_tools


async def test_live_pid_is_never_replaced(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_DIR", str(tmp_path))
    monkeypatch.setattr(stage_start.shutil, "which", lambda *a, **k: "bun")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/main.ts").touch()
    info = tmp_path / "server.json"
    info.write_text(json.dumps({"pid": os.getpid()}))

    async def silent(_):
        return False

    monkeypatch.setattr(stage_start, "_listening", silent)
    assert not await stage_start.start_if_absent(info, 3000)


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout, httpx.WriteError])
async def test_start_only_on_failed_connection(monkeypatch, tmp_path, failure):
    starts, calls = [], []
    monkeypatch.setenv("STAGE_SERVER_FILE", str(tmp_path / "server.json"))
    monkeypatch.delenv("STAGE_URL", raising=False)

    async def request(self, method, url, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise failure("unreachable")
        return httpx.Response(200, json={"ok": True})

    async def start(path, port):
        starts.append(port)
        path.write_text(json.dumps({"port": port, "token": "new"}))
        return True

    monkeypatch.setattr(httpx.AsyncClient, "request", request)
    monkeypatch.setattr(stage_tools, "start_if_absent", start)
    client = stage_tools.StageClient()
    if failure is httpx.ConnectError:
        assert await client.post("/api/chat/send", {}) == {"ok": True}
        assert starts == [3000] and calls[1]["headers"]["X-Stage-Token"] == "new"
    else:
        with pytest.raises(stage_tools.StageUnavailable):
            await client.post("/api/chat/send", {})
        assert not starts and len(calls) == 1

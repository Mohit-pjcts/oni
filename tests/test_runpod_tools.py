import base64
import json

import httpx
import pytest

from oni import caps
from oni.tools import runpod_tools as rp
from oni.tools.server import build_server

from .helpers import call, make_ctx


class FakeRunPod:
    """Mock of both RunPod hosts (REST pods + serverless runner). Records every request."""

    def __init__(self, cost_per_hr=0.69, fail_create=False):
        self.cost, self.fail_create = cost_per_hr, fail_create
        self.requests, self.deleted, self.status_script = [], [], []
        self.pods = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["authorization"] == "Bearer rp-test"
        path, m = request.url.path, request.method
        if m == "POST" and path == "/v2/pods":
            if self.fail_create:
                return httpx.Response(500, text="no capacity")
            self.pods += 1
            return httpx.Response(201, json={"id": f"pod{self.pods}", "cost": self.cost})
        if m == "DELETE" and path.startswith("/v2/pods/"):
            self.deleted.append(path.rsplit("/", 1)[1])
            return httpx.Response(204)
        if m == "POST" and path.endswith("/run"):
            return httpx.Response(200, json={"id": "run1", "status": "IN_QUEUE"})
        if "/status/" in path:
            return httpx.Response(200, json=self.status_script.pop(0))
        return httpx.Response(404)


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNPOD_API_KEY", "rp-test")
    monkeypatch.setenv("RUNPOD_MONTHLY_CAP_USD", "20")

    def make(**kw):
        fake, clock = FakeRunPod(**kw), Clock()

        async def no_sleep(_):
            clock.t += rp.POLL_S

        ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
        ctx.extras.update(http_transport=httpx.MockTransport(fake.handler), clock=clock, sleep=no_sleep)
        return build_server(ctx), ctx, fake, clock

    return make


async def test_pod_lifecycle_reserves_settles_real_cost_and_terminates(setup):
    server, ctx, fake, clock = setup()
    out = await call(server, "runpod_create_pod", image="runpod/pytorch", max_hours=2, name="lora")
    assert "Pod pod1 started" in out and "$0.69/h" in out
    assert ctx.ledger.month_total("runpod") == pytest.approx(1.38)  # real rate x max hours, held until it ends
    body = json.loads(fake.requests[0].content)
    assert body["name"] == "oni-lora" and body["gpu"] == {"id": "NVIDIA GeForce RTX 4090", "count": 1} and body["image"] == "runpod/pytorch"
    clock.t += 1800  # half an hour of use
    out = await call(server, "runpod_terminate_pod", pod_id="pod1")
    assert "Cost recorded: $0.3" in out and fake.deleted == ["pod1"]  # 0.5 h x $0.69 = $0.345
    assert ctx.ledger.month_total("runpod") == pytest.approx(0.345, abs=0.01)  # refund of the unused 1.5h
    assert "No pods running" in await call(server, "runpod_status")


async def test_watchdog_terminates_overdue_pods_and_settles(setup):
    server, ctx, fake, clock = setup()
    await call(server, "runpod_create_pod", image="img", max_hours=1)
    dog = ctx.extras["watchdog"]
    assert await dog.sweep() == []  # not due yet
    clock.t += 3601
    assert await dog.sweep() == ["pod1"] and fake.deleted == ["pod1"]
    assert ctx.ledger.month_total("runpod") == pytest.approx(0.69, abs=0.01)
    assert await dog.sweep() == []  # idempotent


async def test_hard_cap_refuses_before_any_paid_call(setup):
    server, ctx, fake, _ = setup()
    ctx.ledger.reserve("runpod", "earlier", 19.0, 20)  # $19 already spent this month
    out = await call(server, "runpod_create_pod", image="img", gpu="NVIDIA H100 80GB HBM3", max_hours=1)
    assert out.startswith("Error: refused") and "monthly cap" in out
    assert fake.requests == []  # failed closed with no API call at all
    out = await call(server, "runpod_run_job", endpoint_id="e1", input={}, max_cost_usd=5)
    assert out.startswith("Error: refused") and fake.requests == []


async def test_without_the_cap_paid_work_runs_and_is_still_counted_until_it_is_switched_on_again(setup):
    server, ctx, fake, _ = setup()
    ctx.ledger.reserve("runpod", "earlier", 19.9, 20)
    caps.switch(ctx.settings.data_dir, {"runpod": False})
    assert "Pod pod1 started" in await call(server, "runpod_create_pod", image="img", max_hours=1)
    assert ctx.ledger.month_total("runpod") > 20 and "switched the monthly cap off" in await call(server, "runpod_status")
    caps.switch(ctx.settings.data_dir, {"runpod": True})
    sent = len(fake.requests)
    assert (await call(server, "runpod_create_pod", image="img", max_hours=1)).startswith("Error: refused") and len(fake.requests) == sent


async def test_real_rate_above_estimate_that_breaks_the_cap_is_terminated_immediately(setup):
    server, ctx, fake, _ = setup(cost_per_hr=9.0)  # far above the table estimate for a 4090 ($0.80/h)
    ctx.ledger.reserve("runpod", "earlier", 8.0, 20)
    out = await call(server, "runpod_create_pod", image="img", max_hours=2)  # est $1.60 fits; real $18 does not
    assert "terminated immediately" in out and fake.deleted == ["pod1"]
    assert ctx.ledger.month_total("runpod") < 9.0  # the $18 hold was replaced by ~1 minute of real cost


async def test_create_failure_releases_the_reservation_and_is_not_retried(setup):
    server, ctx, fake, _ = setup(fail_create=True)
    out = await call(server, "runpod_create_pod", image="img")
    assert out.startswith("Error: RunPod 500")
    assert ctx.ledger.month_total("runpod") == 0 and len(fake.requests) == 1


async def test_pod_limits_and_validation(setup):
    server, _, fake, _ = setup()
    assert "between 0.1 and 6" in await call(server, "runpod_create_pod", image="i", max_hours=24)
    await call(server, "runpod_create_pod", image="i", max_hours=1)
    await call(server, "runpod_create_pod", image="i", max_hours=1)
    assert "already running" in await call(server, "runpod_create_pod", image="i", max_hours=1)
    assert len([r for r in fake.requests if r.method == "POST"]) == 2


async def test_serverless_job_saves_media_and_settles_by_execution_time(setup):
    server, ctx, fake, _ = setup()
    png = base64.b64encode(b"\x89PNGdata").decode()
    fake.status_script = [
        {"status": "IN_PROGRESS"},
        {"status": "COMPLETED", "executionTime": 12000,
         "output": {"images": [{"filename": "cat.png", "type": "base64", "data": png}]}},
    ]
    out = await call(server, "runpod_run_job", endpoint_id="e1", input={"prompt": "cat"}, max_cost_usd=2, name="cat")
    assert "completed" in out and "Saved to the Media Library" in out
    item = ctx.media.list("image")[0]
    assert item.path.read_bytes() == b"\x89PNGdata" and item.meta["engine"] == "runpod"
    assert ctx.ledger.month_total("runpod") == pytest.approx(0.012)  # 12 s x $0.001, not the $2 reservation


async def test_slow_job_keeps_its_reservation_until_checked(setup):
    server, ctx, fake, _ = setup()
    fake.status_script = [{"status": "IN_PROGRESS"}] * 50
    out = await call(server, "runpod_run_job", endpoint_id="e1", input={}, max_cost_usd=1.5, wait_seconds=10)
    assert "still IN_PROGRESS" in out and "runpod_job_status" in out
    assert ctx.ledger.month_total("runpod") == pytest.approx(1.5)
    fake.status_script = [{"status": "FAILED", "error": "OOM", "executionTime": 3000}]
    out = await call(server, "runpod_job_status", endpoint_id="e1", run_id="run1")
    assert "FAILED: OOM" in out and ctx.ledger.month_total("runpod") == pytest.approx(0.003)
    fake.status_script = [{"status": "FAILED", "error": "OOM", "executionTime": 3000}]
    await call(server, "runpod_job_status", endpoint_id="e1", run_id="run1")
    assert ctx.ledger.month_total("runpod") == pytest.approx(0.003)  # re-checking does not double count


def test_extract_media_ignores_non_files():
    assert rp.extract_media({"text": "hi", "n": 1}) == []
    assert rp.extract_media({"data": "!!notbase64!!", "type": "base64"}) == []
    assert rp.extract_media([{"filename": "a.mp4", "type": "base64", "data": base64.b64encode(b"v").decode()}]) == [("a.mp4", b"v")]


async def test_missing_key_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)

    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.extras["http_transport"] = httpx.MockTransport(lambda r: httpx.Response(500))
    out = await call(build_server(ctx), "runpod_create_pod", image="i")
    assert out == "Error: RUNPOD_API_KEY is not set in Oni's .env."
    assert ctx.ledger.month_total("runpod") == 0


async def test_hf_token_goes_to_the_pod_only_when_asked(setup, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_" + "a" * 30)
    server, _, fake, _ = setup()
    await call(server, "runpod_create_pod", image="img", max_hours=1)
    assert "HF_TOKEN" not in json.loads(fake.requests[0].content)["env"]  # off by default
    await call(server, "runpod_terminate_pod", pod_id="pod1")
    await call(server, "runpod_create_pod", image="img", max_hours=1, with_hf_token=True, env={"X": "1"})
    assert json.loads(fake.requests[2].content)["env"] == {"X": "1", "HF_TOKEN": "hf_" + "a" * 30}


async def test_hf_token_requested_but_missing_is_refused_without_reserving_spend(setup, monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    server, ctx, fake, _ = setup()
    out = await call(server, "runpod_create_pod", image="img", with_hf_token=True)
    assert "HF_TOKEN is not set" in out and ctx.ledger.month_total("runpod") == 0 and fake.requests == []

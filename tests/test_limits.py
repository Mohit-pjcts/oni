"""oni.limits: the Cost tab's per-provider readers, with fake files and a mocked HTTP transport (no real calls)."""

import json
from pathlib import Path

import httpx

from oni import limits
from oni.spend import Ledger
from oni.usage import CodexUsage


def _rollout(root: Path, name: str, events: list[dict]) -> Path:
    d = root / "2026" / "12" / "14"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"rollout-{name}.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return p


def test_codex_reads_the_newest_rate_limit_snapshot(tmp_path: Path) -> None:
    rl = {"primary": {"used_percent": 87.0, "window_minutes": 300, "resets_at": 1797261514},
          "secondary": {"used_percent": 14.0, "window_minutes": 10080, "resets_at": 1797784074},
          "credits": {"has_credits": False, "balance": "0"}}
    _rollout(tmp_path, "a", [{"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {**rl, "primary": {"used_percent": 10}}}},
                             {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": rl}},
                             {"type": "event_msg", "payload": {"type": "agent_message"}}])
    out = limits.codex(tmp_path)
    assert out["five_hour"] == {"used": 0.87, "window_minutes": 300, "resets_at": 1797261514}
    assert out["weekly"]["used"] == 0.14 and out["credits"] is None


def test_codex_without_sessions_explains_itself(tmp_path: Path) -> None:
    assert "error" in limits.codex(tmp_path / "missing")
    _rollout(tmp_path, "b", [{"type": "event_msg", "payload": {"type": "agent_message"}}])
    assert "first turn" in limits.codex(tmp_path)["error"]


def test_what_codex_told_the_engine_counts_when_it_is_newer(tmp_path: Path) -> None:
    _rollout(tmp_path, "a", [{"type": "event_msg", "payload": {"rate_limits": {"primary": {"used_percent": 10}}}}])
    usage = CodexUsage()
    assert limits.codex_now(usage, tmp_path)["five_hour"]["used"] == 0.1
    usage.update({"primary": {"usedPercent": 30, "windowDurationMins": 300}, "secondary": {"usedPercent": 40, "windowDurationMins": 10080}, "planType": "plus"})
    now = limits.codex_now(usage, tmp_path)
    assert (now["five_hour"]["used"], now["weekly"]["used"], now["plan"]) == (0.3, 0.4, "plus") and set(now) == set(limits.codex(tmp_path))


async def test_runpod_reports_ledger_against_cap_and_balance(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("RUNPOD_API_KEY", "test-key")
    ledger = Ledger(tmp_path / "spend.sqlite")
    ledger.reserve("runpod", "job1", 1.5, 20)
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"data": {"myself": {"clientBalance": 4.25, "currentSpendPerHr": 0.3}}})

    out = await limits.runpod(ledger, 20.0, httpx.MockTransport(handler))
    assert out["spent"] == 1.5 and out["cap"] == 20.0 and out["balance"] == 4.25 and out["spend_per_hour"] == 0.3
    assert seen["auth"] == "Bearer test-key"


async def test_elevenlabs_reports_characters_left(monkeypatch) -> None:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    body = {"character_count": 9000, "character_limit": 30000, "tier": "starter", "next_character_count_reset_unix": 1799000000}
    out = await limits.elevenlabs(httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    assert out == {**out, "used": 9000, "limit": 30000, "left": 21000, "tier": "starter", "resets_at": 1799000000}

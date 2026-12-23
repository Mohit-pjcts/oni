import httpx
import pytest

from oni import caps
from oni.tools.server import build_server

from .helpers import call, make_ctx


class FakeEleven:
    """Mock ElevenLabs HTTP API; records every request so tests can assert on what was sent."""

    def __init__(self, limit=10_000, used=0, fail=None):
        self.limit, self.used, self.fail, self.requests = limit, used, fail, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        assert request.headers["xi-api-key"] == "test-key"
        if path.endswith("/user/subscription"):
            return httpx.Response(200, json={"character_limit": self.limit, "character_count": self.used})
        if self.fail:
            return httpx.Response(self.fail, text="quota_exceeded")
        if path.endswith("/speech-to-text"):
            return httpx.Response(200, json={"text": "hello world", "language_code": "eng"})
        self.used += 100
        return httpx.Response(200, content=b"ID3audio")

    def paid(self):
        return [r for r in self.requests if not r.url.path.endswith("/user/subscription")]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")

    def make(**kw):
        fake = FakeEleven(**kw)
        ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
        ctx.extras["http_transport"] = httpx.MockTransport(fake.handler)
        return build_server(ctx), ctx, fake

    return make


async def test_speech_saves_audio_with_sidecar_and_reports_credits(setup):
    server, ctx, fake = setup()
    out = await call(server, "elevenlabs_speech", text="Hello there", name="greeting")
    assert "Saved to the Media Library" in out and "credits left: 9900" in out
    item = ctx.media.list("audio")[0]
    assert item.path.read_bytes() == b"ID3audio" and item.meta["engine"] == "elevenlabs"
    sent = fake.paid()[0]
    assert b"Hello there" in sent.content and "text-to-speech" in sent.url.path


async def test_low_credits_fail_closed_without_a_paid_call(setup):
    server, ctx, fake = setup(limit=1000, used=800)  # 200 left, below the 300 reserve
    out = await call(server, "elevenlabs_speech", text="Hi")
    assert out.startswith("Error: Not enough ElevenLabs credits") and "Overage is never used" in out
    assert fake.paid() == [] and ctx.media.list() == []
    server2, _, fake2 = setup(limit=1000, used=0)
    assert (await call(server2, "elevenlabs_music", prompt="lofi", seconds=120)).startswith("Error: Not enough")
    assert fake2.paid() == []  # 2 minutes of music is estimated at 2000 credits


async def test_without_the_reserve_only_what_the_plan_includes_can_be_used(setup):
    server, ctx, fake = setup(limit=1000, used=800)
    caps.switch(ctx.settings.data_dir, {"elevenlabs": False})
    assert "Saved to the Media Library" in await call(server, "elevenlabs_speech", text="Hi")
    assert (await call(server, "elevenlabs_music", prompt="lofi", seconds=60)).startswith("Error: Not enough") and len(fake.paid()) == 1


async def test_api_errors_are_data_and_never_retried(setup):
    server, _, fake = setup(fail=402)
    out = await call(server, "elevenlabs_sound_effect", description="rain", seconds=3)
    assert out.startswith("Error: ElevenLabs 402")
    assert len(fake.paid()) == 1  # one attempt, no silent retry of a billable call


async def test_input_validation(setup):
    server, _, fake = setup()
    assert "no text" in await call(server, "elevenlabs_speech", text="  ")
    assert "limit per call" in await call(server, "elevenlabs_speech", text="x" * 6000)
    assert "between 0.5 and 22" in await call(server, "elevenlabs_sound_effect", description="x", seconds=60)
    assert "between 10 and 120" in await call(server, "elevenlabs_music", prompt="x", seconds=5)
    assert "file not found" in await call(server, "elevenlabs_transcribe", path="/nope.wav")
    assert fake.requests == []


async def test_missing_key_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    ctx.extras["http_transport"] = httpx.MockTransport(lambda r: httpx.Response(500))
    out = await call(build_server(ctx), "elevenlabs_credits")
    assert out == "Error: ELEVENLABS_API_KEY is not set in Oni's .env."


async def test_transcribe_and_credits(setup, tmp_path):
    server, _, fake = setup()
    audio = tmp_path / "clip.wav"
    audio.write_bytes(b"RIFF")
    assert await call(server, "elevenlabs_transcribe", path=str(audio)) == "[language: eng]\nhello world"
    assert "10000 ElevenLabs credits left" in await call(server, "elevenlabs_credits")
    assert any(r.url.path.endswith("/speech-to-text") for r in fake.requests)


async def test_a_voiceover_naming_mohit_uses_the_pronunciation_dictionary(setup, monkeypatch):
    import json

    from oni import pronunciation

    monkeypatch.setenv("ELEVENLABS_PRONUNCIATION_ID", "dict123")
    monkeypatch.setenv("ELEVENLABS_PRONUNCIATION_VERSION", "ver9")
    server, _, fake = setup()
    await call(server, "elevenlabs_speech", text="Good morning, Mohit.")
    body = json.loads(fake.paid()[0].content)
    assert body["model_id"] == pronunciation.PHONEME_MODEL
    assert body["pronunciation_dictionary_locators"] == [{"pronunciation_dictionary_id": "dict123", "version_id": "ver9"}]
    await call(server, "elevenlabs_speech", text="Good morning, everyone.")
    plain = json.loads(fake.paid()[1].content)
    assert plain["model_id"] == "eleven_flash_v2_5" and "pronunciation_dictionary_locators" not in plain


def test_the_rules_say_moh_hith_with_a_short_i():
    from oni import pronunciation

    assert pronunciation.IPA == "moʊ.hɪθ"
    assert all(r["type"] == "phoneme" and r["alphabet"] == "ipa" and r["phoneme"] == "moʊ.hɪθ" for r in pronunciation.RULES)
    assert pronunciation.apply("Mohit", {"model_id": "m"}) == {"model_id": "m"}  # no dictionary created yet: unchanged


def test_the_voice_agent_gets_the_dictionary_when_there_is_one():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("cva", Path(__file__).resolve().parents[1] / "scripts" / "create_voice_agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    loc = {"pronunciation_dictionary_id": "d", "version_id": "v"}
    assert mod.body("voice", loc)["conversation_config"]["tts"]["pronunciation_dictionary_locators"] == [loc]
    assert "pronunciation_dictionary_locators" not in mod.body("voice")["conversation_config"]["tts"]

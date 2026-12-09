from pathlib import Path

from fastapi.testclient import TestClient
from home_hub import config, voice_api

EXAMPLE = Path(__file__).resolve().parents[1] / "household.example.toml"


def client(monkeypatch, tmp_path):
    monkeypatch.setenv("HOUSEHOLD_FILE", str(EXAMPLE))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("DB_FILE", str(tmp_path / "hub.sqlite"))
    config.get_settings.cache_clear()
    from home_hub.main import app

    return TestClient(app)


def test_saves_clip_and_keeps_newest(monkeypatch, tmp_path):
    monkeypatch.setattr(voice_api, "KEEP_CLIPS", 2)
    with client(monkeypatch, tmp_path) as c:
        d = tmp_path / "voice-samples"
        d.mkdir()
        for n in ("20200101-000000.webm", "20200101-000001.webm"):
            (d / n).write_bytes(b"old")
        r = c.post("/api/voice/sample", content=b"OggS...", headers={"content-type": "audio/webm;codecs=opus"})
        assert r.status_code == 201 and r.json()["bytes"] == 7
    assert len(list(d.iterdir())) == 2 and not (d / "20200101-000000.webm").exists()


def test_rejects_non_audio_empty_and_huge(monkeypatch, tmp_path):
    monkeypatch.setattr(voice_api, "MAX_CLIP_BYTES", 10)
    with client(monkeypatch, tmp_path) as c:
        assert c.post("/api/voice/sample", content=b"x", headers={"content-type": "text/html"}).status_code == 415
        assert c.post("/api/voice/sample", content=b"", headers={"content-type": "audio/webm"}).status_code == 422
        assert c.post("/api/voice/sample", content=b"x" * 50,
                      headers={"content-type": "audio/webm"}).status_code == 413


class FakeTranscriber:
    def __init__(self, fail=False):
        self.fail = fail
        self.got = []

    def status(self):
        return {"enabled": True, "model": "tiny.en", "state": "ready", "error": None}

    async def transcribe(self, audio, suffix):
        if self.fail:
            raise RuntimeError("bad audio")
        self.got.append((audio, suffix))
        return {"text": "add milk to Costco", "seconds": 0.4, "audio_seconds": 2.0}


def test_transcribe_off_by_default(monkeypatch, tmp_path):
    with client(monkeypatch, tmp_path) as c:
        assert c.get("/api/voice/status").json() == {"enabled": False}
        r = c.post("/api/voice/transcribe", content=b"x", headers={"content-type": "audio/webm"})
        assert r.status_code == 503


def test_transcribe_with_model(monkeypatch, tmp_path):
    with client(monkeypatch, tmp_path) as c:
        fake = FakeTranscriber()
        c.app.state.transcriber = fake
        assert c.get("/api/voice/status").json()["state"] == "ready"
        r = c.post("/api/voice/transcribe", content=b"OggS",
                   headers={"content-type": "audio/webm;codecs=opus"})
        assert r.json()["text"] == "add milk to Costco" and fake.got == [(b"OggS", "webm")]
        assert c.post("/api/voice/transcribe", content=b"x",
                      headers={"content-type": "text/plain"}).status_code == 415
        c.app.state.transcriber = FakeTranscriber(fail=True)
        assert c.post("/api/voice/transcribe", content=b"x",
                      headers={"content-type": "audio/webm"}).status_code == 502


def test_transcriber_hint_and_threads():
    from home_hub.voice import Transcriber

    t = Transcriber("tiny.en", 4, ["Alex", "H-Mart"])
    assert "Alex, H-Mart" in t.hint and "grocery" in t.hint
    assert t.status()["state"] == "loading"

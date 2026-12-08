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

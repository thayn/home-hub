import pytest


@pytest.fixture(autouse=True)
def _no_real_speech_model(monkeypatch):
    """Tests never load a real Whisper model; voice tests opt in with a stand-in."""
    monkeypatch.setenv("VOICE_MODEL", "")

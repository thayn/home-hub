import sys
import types
from types import SimpleNamespace as NS

from home_hub import voice_bench


def test_bench_reports_each_model(monkeypatch, tmp_path, capsys):
    (tmp_path / "a.webm").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("skip me")

    class Model:
        def __init__(self, name, **kw):
            if name == "broken.en":
                raise OSError("download refused")
            assert kw["compute_type"] == "int8"

        def transcribe(self, path, **kw):
            assert kw["language"] == "en" and "Costco" in kw["initial_prompt"]
            return iter([NS(text=" add milk to Costco ")]), NS(duration=5.0)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    assert voice_bench.main(["--dir", str(tmp_path), "--models", "tiny.en", "broken.en"]) == 0
    out = capsys.readouterr()
    assert "a.webm" in out.out and "'add milk to Costco'" in out.out and "notes.txt" not in out.out
    assert "conversational" in out.out
    assert "broken.en: couldn't load" in out.err


def test_bench_without_clips(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=object))
    assert voice_bench.main(["--dir", str(tmp_path)]) == 1
    assert "No clips" in capsys.readouterr().err

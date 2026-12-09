"""Local speech-to-text for the Ask box (faster-whisper, on the hub's CPU).

Optional: needs the `voice` extra and VOICE_MODEL set (default tiny.en, which
matched base.en's accuracy on the mudroom clips at a fraction of the time).
The model loads in the background at startup, so the first question isn't slow.
Audio never leaves the hub.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
from typing import Any

BASE_HINT = "Family hub. Chores, calendar, dinner plan, recipes, grocery list."


class Transcriber:
    def __init__(self, model: str, threads: int, hint_words: list[str]):
        self.model_name = model
        self.threads = threads
        # Names Whisper should expect (people, lists) — taken from household.toml at runtime.
        self.hint = BASE_HINT + " " + ", ".join(hint_words) + "."
        self._model: Any = None
        self._error: str | None = None
        self._loading: asyncio.Task | None = None
        self._lock = asyncio.Lock()  # one transcription at a time on a small CPU

    @staticmethod
    def available() -> bool:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self) -> Any:
        from faster_whisper import WhisperModel

        return WhisperModel(self.model_name, device="cpu", compute_type="int8",
                            cpu_threads=self.threads)

    def start(self) -> None:
        """Begin loading in the background (call from the app's startup)."""
        async def load() -> None:
            try:
                self._model = await asyncio.to_thread(self._load)
            except Exception as exc:  # noqa: BLE001 - reported via status()
                self._error = f"{type(exc).__name__}: {exc}"
        self._loading = asyncio.create_task(load())

    def status(self) -> dict:
        state = "ready" if self._model else "error" if self._error else "loading"
        return {"enabled": True, "model": self.model_name, "state": state, "error": self._error}

    async def transcribe(self, audio: bytes, suffix: str) -> dict:
        if self._model is None and self._loading:
            await self._loading
        if self._model is None:
            raise RuntimeError(self._error or "The speech model isn't loaded.")
        async with self._lock:
            return await asyncio.to_thread(self._run, audio, suffix)

    def _run(self, audio: bytes, suffix: str) -> dict:
        fd, path = tempfile.mkstemp(suffix="." + suffix)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(audio)
            t0 = time.perf_counter()
            segments, info = self._model.transcribe(
                path, language="en", beam_size=1, vad_filter=True, initial_prompt=self.hint)
            text = " ".join(s.text.strip() for s in segments).strip()
            return {"text": text, "seconds": round(time.perf_counter() - t0, 2),
                    "audio_seconds": round(info.duration, 1)}
        finally:
            os.unlink(path)

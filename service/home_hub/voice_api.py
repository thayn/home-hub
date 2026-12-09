"""Voice groundwork: keep test clips recorded on the panel, for the Whisper speed test."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/voice", tags=["voice"])
MAX_CLIP_BYTES = 2_000_000  # ~a minute of compressed speech
KEEP_CLIPS = 20
TYPES = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/wav": "wav"}


def sample_dir(request: Request) -> Path:
    return request.app.state.data_dir / "voice-samples"


async def _read_clip(request: Request) -> tuple[bytes, str]:
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind not in TYPES:
        raise HTTPException(415, "Send an audio recording.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_CLIP_BYTES:
            raise HTTPException(413, "That clip is too long.")
    if not body:
        raise HTTPException(422, "The clip is empty.")
    return body, kind


@router.get("/status")
async def status(request: Request) -> dict:
    t = request.app.state.transcriber
    return t.status() if t else {"enabled": False}


@router.post("/transcribe")
async def transcribe(request: Request) -> dict:
    """Speech → text for the Ask box. The audio is transcribed on the hub and discarded."""
    t = request.app.state.transcriber
    if t is None:
        raise HTTPException(503, "Voice isn't set up on the hub.")
    body, kind = await _read_clip(request)
    try:
        return await t.transcribe(body, TYPES[kind])
    except Exception as exc:
        raise HTTPException(502, "Couldn't make out that recording. Try again?") from exc


@router.post("/sample", status_code=201)
async def save_sample(request: Request) -> dict:
    body, kind = await _read_clip(request)
    d = sample_dir(request)
    d.mkdir(parents=True, exist_ok=True)
    name = f"{datetime.now():%Y%m%d-%H%M%S}.{TYPES[kind]}"
    (d / name).write_bytes(body)
    for old in sorted(d.iterdir())[:-KEEP_CLIPS]:  # keep the newest few
        old.unlink(missing_ok=True)
    return {"ok": True, "file": name, "bytes": len(body)}

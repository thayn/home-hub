"""Time local speech-to-text (faster-whisper) on clips recorded at the panel.

Run in the container as the hub user, after saving a few clips from /mictest.html:

    .venv/bin/pip install -q -e '.[voice]'
    .venv/bin/python -m home_hub.voice_bench

For each model size it reports load time, and per clip the transcription time
against the clip's length. Under ~1.5 s for a 5 s clip feels conversational.
The first run downloads each model once (tiny ≈ 75 MB, base ≈ 150 MB, small ≈ 480 MB).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from .config import get_settings

DEFAULT_MODELS = ["tiny.en", "base.en", "small.en"]
HINT = "Family hub. Add milk to Costco. What's for dinner tomorrow? Chores, calendar, grocery list."


def _mem_mb() -> str:
    try:
        lines = Path("/proc/meminfo").read_text().splitlines()
        info = {k.strip(): v for k, v in (ln.split(":", 1) for ln in lines)}
        total = int(info["MemTotal"].split()[0]) // 1024
        free = int(info["MemAvailable"].split()[0]) // 1024
        return f"{free} MB free of {total} MB"
    except (OSError, KeyError, ValueError):
        return "unknown"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    ap.add_argument("--dir", help="Folder of clips (default: data/voice-samples next to the database)")
    ap.add_argument("--threads", type=int, default=os.cpu_count() or 4)
    args = ap.parse_args(argv)

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("faster-whisper isn't installed. Run: .venv/bin/pip install -q -e '.[voice]'", file=sys.stderr)
        return 1

    folder = Path(args.dir) if args.dir else Path(get_settings().db_file).parent / "voice-samples"
    clips = sorted(p for p in folder.glob("*") if p.suffix in {".webm", ".ogg", ".m4a", ".wav"})
    if not clips:
        print(f"No clips in {folder}. Save some from /mictest.html first.", file=sys.stderr)
        return 1

    print(f"CPU threads: {args.threads} · memory: {_mem_mb()} · clips: {len(clips)}\n")
    summary = []
    for name in args.models:
        t0 = time.perf_counter()
        try:
            model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=args.threads)
        except Exception as exc:  # noqa: BLE001 - usually the one-time download
            print(f"== {name}: couldn't load ({type(exc).__name__}: {exc}).\n"
                  "   The first run downloads the model from huggingface.co; check the "
                  "container's internet access.\n", file=sys.stderr)
            continue
        load = time.perf_counter() - t0
        print(f"== {name}  (loaded in {load:.1f} s)")
        ratios = []
        for clip in clips:
            t0 = time.perf_counter()
            segments, info = model.transcribe(str(clip), language="en", beam_size=1,
                                              vad_filter=True, initial_prompt=HINT)
            text = " ".join(s.text.strip() for s in segments)  # decoding happens here
            took = time.perf_counter() - t0
            ratios.append(took / max(info.duration, 0.1))
            print(f"  {clip.name}: {took:.2f} s for {info.duration:.1f} s of audio  →  {text!r}")
        avg = sum(ratios) / len(ratios)
        summary.append((name, avg))
        print(f"  average: {avg * 5:.2f} s per 5 s clip\n")
        del model
    print("Summary (time to transcribe a 5 s clip):")
    for name, avg in summary:
        feel = "conversational" if avg * 5 <= 1.5 else "usable" if avg * 5 <= 3 else "too slow"
        print(f"  {name:10s} {avg * 5:5.2f} s   {feel}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

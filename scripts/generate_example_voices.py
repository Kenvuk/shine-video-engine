#!/usr/bin/env python3
"""Regenerate the per-example voice tracks with Edge-TTS (free, no API key).

For every ``examples/<slug>/script.json`` that has a ``voice_path`` pointing at
``/app/shine_data/voice/examples/<name>.mp3``, this writes
``sample_assets/voice/examples/<name>.mp3`` using the script text and the voice
``en-US-AriaNeural`` — the same voice/service that produced the bundled
``sample_assets/voice/demo_voice.mp3``.

Requires network access and the ``edge-tts`` CLI (``pip install edge-tts``).
Usage:
    python scripts/generate_example_voices.py            # all examples
    python scripts/generate_example_voices.py hero       # one slug
"""
from __future__ import annotations

import json
import pathlib
import os
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
VOICE_DIR = ROOT / "sample_assets" / "voice" / "examples"
VOICE = "en-US-AriaNeural"
FORCE = os.environ.get("FORCE") == "1"


def main(argv: list[str]) -> int:
    edge = shutil.which("edge-tts")
    if not edge:
        print("edge-tts CLI not found — install it with: pip install edge-tts", file=sys.stderr)
        return 2
    wanted = set(argv[1:])
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    made = 0
    failures: list[str] = []
    for script_json in sorted(EXAMPLES.glob("*/script.json")):
        slug = script_json.parent.name
        if wanted and slug not in wanted:
            continue
        payload = json.loads(script_json.read_text(encoding="utf-8"))
        voice_path = payload.get("voice_path", "")
        prefix = "/app/shine_data/voice/examples/"
        if not voice_path.startswith(prefix):
            print(f"skip {slug}: voice_path {voice_path!r} is not under {prefix}")
            continue
        out = VOICE_DIR / pathlib.Path(voice_path).name
        text = payload.get("script") or payload.get("text") or ""
        if not text:
            print(f"skip {slug}: no script text")
            continue
        print(f"[{slug}] {VOICE}: {len(text)} chars -> {out.relative_to(ROOT)}")
        if out.exists() and out.stat().st_size < 1024:
            out.unlink()
        if out.exists() and not FORCE:
            print(f"  exists ({out.stat().st_size} bytes) — skip (FORCE=1 to regenerate)")
            continue
        ok = False
        for attempt in range(1, 4):
            try:
                subprocess.run([edge, "--voice", VOICE, "--text", text, "--write-media", str(out)],
                               check=True)
                ok = out.exists() and out.stat().st_size > 1024
                if ok:
                    break
            except subprocess.CalledProcessError as exc:
                print(f"  attempt {attempt} failed: {exc}")
            time.sleep(3 * attempt)
        if not ok:
            print(f"  FAILED {slug} — rerun this script (needs network)")
            failures.append(slug)
            continue
        made += 1
    print(f"done: {made} voice file(s) written to {VOICE_DIR.relative_to(ROOT)}")
    if failures:
        print("failed slugs:", ", ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

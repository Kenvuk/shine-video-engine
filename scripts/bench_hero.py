#!/usr/bin/env python3
"""Benchmark: render one bundled example directly with the engine and report timings + peak RSS.

Usage (from repo root; bare-metal, needs `pip install -r requirements.txt` + ffmpeg):

    python scripts/bench_hero.py            # hero example (15 s)
    python scripts/bench_hero.py sale-promo # any examples/<slug>

It imports the engine in-process (same renderer the HTTP route calls: shorts_v8.render_shorts),
times the render, and prints JSON with wall_time_sec, render_time_sec, native_bytes and
peak_rss_mb (ru_maxrss for this process). Output goes to ./bench_out/<slug>.mp4 — nothing
in sample_assets/ is touched. Record the numbers (with your hardware) in benchmarks/results.json.
"""
from __future__ import annotations

import json
import os
import pathlib
import resource
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
os.environ.setdefault("SHINE_DATA_DIR", str(ROOT / "sample_assets"))
sys.path.insert(0, str(ROOT))


def main(argv: list[str]) -> int:
    slug = argv[1] if len(argv) > 1 else "hero"
    script_json = ROOT / "examples" / slug / "script.json"
    if not script_json.is_file():
        print(f"no such example: {script_json}", file=sys.stderr)
        return 2
    payload = json.loads(script_json.read_text(encoding="utf-8"))

    import k
    import shorts_v8

    cfg = k.get_config(payload.get("brand", "shine"))
    voice = k._resolve_data_path(payload["voice_path"], cfg)
    if not os.path.exists(voice):
        print(f"voice not found: {payload['voice_path']} -> {voice} (run scripts/generate_example_voices.py?)", file=sys.stderr)
        return 2
    text = payload.get("script") or payload.get("text") or ""
    words = []
    try:
        words = k.WhisperSync(cfg).get_word_timestamps(voice, text)
    except Exception as exc:  # whisper optional
        print(f"whisper unavailable ({exc}) — captions will fall back", file=sys.stderr)

    out_dir = ROOT / "bench_out"
    out_dir.mkdir(exist_ok=True)
    out = str(out_dir / f"{slug}.mp4")

    t0 = time.time()
    ok, res = shorts_v8.render_shorts(
        voice, words, cfg, out,
        pack_name=payload.get("pack", "cinematic"),
        clips_dir=payload.get("clips_dir"),
        seconds=float(payload["seconds"]) if payload.get("seconds") else None,
        log=print,
        script=text,
        background_mode=payload.get("background_mode", "auto"),
        procedural_style=payload.get("procedural_style"),
        seed=int(payload.get("seed", 0) or 0),
    )
    wall = round(time.time() - t0, 1)
    peak_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    result = {
        "slug": slug, "ok": bool(ok), "warm_cache": False,
        "wall_time_sec": wall,
        "plate_cache_hint": "delete sample_assets/cache to force a cold plate bake",
        "native_bytes": os.path.getsize(res) if ok and os.path.exists(res) else 0,
        "peak_rss_mb": peak_mb,
        "output": out if ok else str(res),
        "command": "python scripts/bench_hero.py " + ("" if slug == "hero" else slug),
    }
    print(json.dumps(result, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

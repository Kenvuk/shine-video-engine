# Local business ad

A neighbourhood bakery line over a fluid-distortions plate.

- **Slug:** `local-business-ad`
- **Background preset:** `fluid_distortions` (`background_mode: procedural`)
- **Caption style:** default (Mileast) — fixed brand style, no preset field in the payload
- **Voice:** Edge-TTS en-US-AriaNeural — regenerate with `python scripts/generate_example_voices.py local-business-ad` (needs network)
- **Requested length:** 10 s · **measured output duration:** 10.112 s · 1080×1920 @ 30 fps · H.264 + AAC

## Command

```bash
make example SLUG=local-business-ad        # Docker: pull image → start → POST script.json → print output path
```

Bare-metal:

```bash
SHINE_DATA_DIR="$PWD/sample_assets" python k.py &
curl -sS -X POST http://127.0.0.1:5000/create_video_shorts \
  -H 'Content-Type: application/json' --data-binary @examples/local-business-ad/script.json
```

## Measured run (this repo, 2026-12-25)

| | |
|---|---|
| Render time (engine, wall) | **156.2 s** |
| Engine-native size | 9001961 bytes |
| Committed `output.mp4` | 737606 bytes (re-encode 7.1 s) |
| Hardware | x86_64 — Intel Core i5-8265U (8 threads), 15 GB RAM, Linux 6.12, ffmpeg 7.1.5, Python 3.14.9 |
| Engine commit | `4beca53` |

> Re-encoded with ffmpeg (libx264, crf 30, preset slow, +faststart) from the engine render to keep repo size down. Engine-native file size recorded in render_bytes_native. Visual content identical.

Payload: [`script.json`](script.json) · Metrics: [`meta.json`](meta.json)

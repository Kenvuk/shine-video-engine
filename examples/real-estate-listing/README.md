# Real-estate listing

Listing highlights over an organic flowing-shapes plate.

- **Slug:** `real-estate-listing`
- **Background preset:** `organic_flowing_shapes` (`background_mode: procedural`)
- **Caption style:** default (Mileast) — fixed brand style, no preset field in the payload
- **Voice:** Edge-TTS en-US-AriaNeural — regenerate with `python scripts/generate_example_voices.py real-estate-listing` (needs network)
- **Requested length:** 10 s · **measured output duration:** 10.112 s · 1080×1920 @ 30 fps · H.264 + AAC

## Command

```bash
make example SLUG=real-estate-listing        # Docker: pull image → start → POST script.json → print output path
```

Bare-metal:

```bash
SHINE_DATA_DIR="$PWD/sample_assets" python k.py &
curl -sS -X POST http://127.0.0.1:5000/create_video_shorts \
  -H 'Content-Type: application/json' --data-binary @examples/real-estate-listing/script.json
```

## Measured run (this repo, 2026-12-25)

| | |
|---|---|
| Render time (engine, wall) | **244.6 s** |
| Engine-native size | 3722997 bytes |
| Committed `output.mp4` | 520992 bytes (re-encode 6.1 s) |
| Hardware | x86_64 — Intel Core i5-8265U (8 threads), 15 GB RAM, Linux 6.12, ffmpeg 7.1.5, Python 3.14.9 |
| Engine commit | `4beca53` |

> Re-encoded with ffmpeg (libx264, crf 30, preset slow, +faststart) from the engine render to keep repo size down. Engine-native file size recorded in render_bytes_native. Visual content identical.

Payload: [`script.json`](script.json) · Metrics: [`meta.json`](meta.json)

# Language learning

A vocabulary word and pronunciation over geometric structures.

- **Slug:** `language-learning`
- **Background preset:** `geometric_structures` (`background_mode: procedural`)
- **Caption style:** default (Mileast) — fixed brand style, no preset field in the payload
- **Voice:** Edge-TTS en-US-AriaNeural — regenerate with `python scripts/generate_example_voices.py language-learning` (needs network)
- **Requested length:** 10 s · **measured output duration:** 10.112 s · 1080×1920 @ 30 fps · H.264 + AAC

## Command

```bash
make example SLUG=language-learning        # Docker: pull image → start → POST script.json → print output path
```

Bare-metal:

```bash
SHINE_DATA_DIR="$PWD/sample_assets" python k.py &
curl -sS -X POST http://127.0.0.1:5000/create_video_shorts \
  -H 'Content-Type: application/json' --data-binary @examples/language-learning/script.json
```

## Measured run (this repo, 2026-12-25)

| | |
|---|---|
| Render time (engine, wall) | **215.0 s** |
| Engine-native size | 12034347 bytes |
| Committed `output.mp4` | 892180 bytes (re-encode 7.7 s) |
| Hardware | x86_64 — Intel Core i5-8265U (8 threads), 15 GB RAM, Linux 6.12, ffmpeg 7.1.5, Python 3.14.9 |
| Engine commit | `4beca53` |

> Re-encoded with ffmpeg (libx264, crf 30, preset slow, +faststart) from the engine render to keep repo size down. Engine-native file size recorded in render_bytes_native. Visual content identical.

Payload: [`script.json`](script.json) · Metrics: [`meta.json`](meta.json)

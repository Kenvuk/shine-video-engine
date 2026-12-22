# SHINE Video Engine

A self-hosted, HTTP-driven video production engine in Python (Flask).
It turns text + images/clips + audio into finished short-form and long-form
videos: TTS voice-over, captions, motion backgrounds, effects, FFmpeg
rendering, and async job status — all over a small JSON API.

Built to run on a modest ARM64 VPS (Oracle Ampere A1, 2 vCPU) behind a
reverse proxy or Cloudflare Tunnel, and to be driven by an automation tool
such as n8n.

## What's inside

| File | Role |
|------|------|
| `k.py` | The engine: Flask API, brand configs, TTS pipeline, caption/effect pipeline, video composition, render queue & status |
| `background_engine.py` | Procedural motion backgrounds (gradients, particles, bokeh, grids, etc.) |
| `shorts_v8.py` | Short-form (9:16) renderer used by `/create_video_shorts` |

## Requirements

- Python 3.11+
- `ffmpeg` (and `ffprobe`) on `PATH`
- System fonts (the Docker image installs Liberation + Noto CJK)
- Optional TTS engines/models you choose to enable (Kokoro ONNX, Fish Audio API, Gemini TTS)

```bash
pip install -r requirements.txt
```

## Quick start

```bash
# 1. Create the data directories the engine expects (absolute paths, see note)
sudo mkdir -p /app/shine_data/{backgrounds,voice,final,music,fonts}
sudo mkdir -p /app/Appatheia_data/{backgrounds,voice,final,music,fonts}

# 2. Drop your own assets in
#    /app/shine_data/backgrounds/  images used for backgrounds
#    /app/shine_data/music/        background music
#    /app/shine_data/fonts/        brand fonts

# 3. Configure (see Environment)
export GEMINI_API_KEY=...      # only if you use Gemini TTS
export FISH_API_KEY=...        # only if you use Fish Audio TTS

# 4. Run
python k.py
# -> listening on 0.0.0.0:5000 (waitress when installed, else Flask dev server)
```

Or with Docker:

```bash
docker build -t shine-video-engine .
docker run -p 5000:5000 -v "$PWD/data:/app/shine_data" \
  -e FISH_API_KEY=... -e GEMINI_API_KEY=... \
  shine-video-engine
```

## Environment variables

| Variable | Purpose |
|----------|---------|
| `FISH_API_KEY` | Fish Audio API key for voice synthesis (optional) |
| `FISH_VOICE_ID` | Fish Audio voice model id (has a default) |
| `GEMINI_API_KEY` | API key for Gemini TTS fallback (optional) |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Service-account JSON for Google Drive upload (optional) |
| `GOOGLE_DRIVE_FOLDER_ID` | Drive folder for rendered output (optional) |

No credentials are stored in the code. Optional integrations are lazy-loaded:
missing keys simply disable that path.

## API overview

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Service status, available TTS engines, active features |
| `GET` | `/ping` | Liveness probe |
| `POST` | `/generate_voice` | Text -> TTS audio file (`{"text": "...", "brand": "..."}`) |
| `POST` | `/tts` | Alternate TTS entry point |
| `POST` | `/create_video` (alias `/create_video_ultra_premium`) | Full render: JSON body selects text, images, brand, style; starts the job and returns an id |
| `POST` | `/create_video_shorts` | Short-form vertical render (uses `shorts_v8.py`) |
| `POST` | `/create_longform` | Long-form render |
| `POST` | `/create_longform_premium_v2` | Long-form render with the extended pipeline |
| `GET` | `/render_status`, `/status`, `/video_status` | Current render state / progress |
| `GET` | `/async_status/<job_id>` | Async job result |
| `POST` | `/stop_render` | Abort the running render |
| `POST` | `/render_overlay` | Render with an overlay layer |
| `POST` | `/save_image_from_url` | Download & store an image asset |
| `POST` | `/upload_video` | Register an uploaded video file |
| `GET` | `/get_random_images` | Pick N random images from the data dir |
| `GET` | `/serve_video/<filename>` | Serve a rendered file from the output dir |
| `GET` | `/public_video/<filename>` | Serve a public rendered file |
| `GET` | `/api/status`, `/api/recent_renders`, `/api/logs` | Introspection endpoints |
| `POST` | `/api/clear_render_lock` | Clear a stuck render lock |

Example:

```bash
curl -X POST http://localhost:5000/generate_voice \
  -H 'Content-Type: application/json' \
  -d '{"text":"Hello from the engine","brand":"shine"}'
```

Renders are serialized behind a lock (`RENDER_TIMEOUT` guards long encodes), so
run a single instance per data directory.

## Brands and assets

The engine ships with per-brand configs (`shine`, `apatheia`, `soulaware`) that
select base directories, resolutions, fonts and caption styling. The base
directories are absolute container paths (`/app/shine_data`,
`/app/Appatheia_data`, plus `/app/output/...` for long-form output). To run your
own brand, edit the config dataclasses (around lines 500-780 of `k.py`) and
supply your own images/music/fonts. If you run outside Docker, either create
those directories or change the `base_dir` values.

No media assets are included in this repository — bring your own.

## License

MIT — see [LICENSE](LICENSE).

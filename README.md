<p align="center">
  <img src="docs/cover.png" alt="SHINE Video Engine — turn JSON into finished videos, self-hosted" width="100%">
</p>

<h1 align="center">SHINE Video Engine</h1>

<p align="center">
  <strong>Turn JSON into finished videos.</strong><br>
  Self-hosted · FFmpeg-powered · runs on a 2-vCPU VPS or a Raspberry Pi.<br>
  Voice-over, word-timed captions, procedural motion backgrounds, effects, 9:16 shorts and 16:9 long-form — behind one HTTP API.
</p>

<p align="center">
  <a href="https://github.com/Kenvuk/shine-video-engine/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/Kenvuk/shine-video-engine/actions/workflows/tests.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-f5dc6e.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.11%20to%203.13-3776AB.svg">
  <img alt="Docker" src="https://img.shields.io/badge/docker-compose%20up-2496ED.svg">
</p>

---

## 🎬 See it produce a video

<p align="center">
  <img src="docs/demo.gif" alt="Demo: a 15-second vertical video rendered by the engine from a JSON payload" width="300">
</p>

<p align="center">
  <a href="docs/demo.mp4"><strong>▶ Watch the 15s demo with audio (mp4)</strong></a>
</p>

That clip was rendered by the engine from the bundled sample kit in
`sample_assets/` — a JSON payload with three sentences of script, a demo voice
file, and the procedural background engine. No stock footage, no paid APIs.

## ⚡ One-command quick start (Docker)

```bash
git clone https://github.com/Kenvuk/shine-video-engine.git
cd shine-video-engine
make demo
```

What `make demo` does: builds the image → starts the engine (`docker compose up`) →
waits for `/health` → `POST /create_video_shorts` with the bundled demo payload →
prints where the finished MP4 landed in `sample_assets/final/` → stops the container.

- Measured end-to-end: **5 min 37 s** on a 2-vCPU ARM64 VPS (`aarch64`) — including
  container start, health check and serving; the render itself took 287 s (61 s of that
  is baking the procedural background plate, cached for reruns). On an x86_64 laptop the
  render took 3 min 58 s. First `docker compose build` took 269 s (676 MB image).
- On a machine where port 5000 is taken, run with another host port: `PORT=5050 make demo`.
- No API keys needed: the demo voice is pre-rendered and shipped in `sample_assets/voice/`.
- Output: `1080×1920`, `30 fps`, H.264 + AAC, ~15 s.

Prefer Docker Compose directly?

```bash
docker compose up -d --build
curl -s -X POST http://127.0.0.1:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  --data-binary @sample_assets/demo_payload.json
```

Or run it bare-metal (Python 3.11–3.13; Docker pins 3.11. On 3.13+ `audioop-lts` is installed automatically; Python 3.14 is not yet supported because `kokoro-onnx` pins `<3.14`):

```bash
pip install -r requirements.txt
export SHINE_DATA_DIR="$PWD/sample_assets"   # writable data dir (default: /app/shine_data)
python k.py                                  # http://0.0.0.0:5000
```

## 🧭 Architecture

```mermaid
flowchart LR
    C["Client or n8n or cron"] -->|"JSON over HTTP"| A["Flask API in k.py"]
    A --> V{"Route"}
    V -->|"generate_voice or tts"| T["TTS pipeline: Kokoro, Fish Audio, Gemini"]
    V -->|"create_video_shorts"| S["shorts_v8.py: 9:16 vertical"]
    V -->|"create_longform"| L["Long-form composer: 16:9 images + voice"]
    S --> B["background_engine.py: procedural motion plates"]
    S --> P["Captions and effects: shine cinematic engine"]
    T --> F["FFmpeg render: frames to H.264 + AAC"]
    B --> F
    P --> F
    L --> F
    F --> O["data final output mp4"]
    A -.->|"job id and progress"| ST["async_status and render_status"]
```

The render queue is a single lock — one render at a time per engine instance, so it
stays memory-bounded on small machines. `/render_status` reports live percent + ETA.

## 🧪 API playground

Base URL: `http://localhost:5000`. All bodies are JSON.

<details open>
<summary><strong>1. Generate a voice-over (TTS)</strong></summary>

```bash
curl -s -X POST http://localhost:5000/generate_voice \
  -H 'Content-Type: application/json' \
  -d '{"brand":"shine","text":"Hello from the engine."}'
```

Requires a configured TTS engine (`FISH_API_KEY` or `GEMINI_API_KEY`, or local Kokoro
model files). Returns `{"success": true, "audio_path": "..."}`.
</details>

<details open>
<summary><strong>2. Create a 9:16 short with captions &amp; motion background</strong></summary>

```bash
curl -s -X POST http://localhost:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  -d @sample_assets/demo_payload.json
```

Payload (all fields):

```json
{
  "brand": "shine",
  "script": "Your script becomes a finished video. One JSON request.",
  "voice_path": "/app/shine_data/voice/demo_voice.mp3",
  "background_mode": "procedural",
  "procedural_style": "liquid_gradients",
  "seed": 42,
  "seconds": 15
}
```

- `voice_path` — optional. If omitted (or missing) the engine runs TTS on `script`.
- `background_mode` — `procedural` (generated), `clips` (stock clips in `clips/raw`), or `auto`.
- `procedural_style` — one of `liquid_gradients`, `floating_particles`, `volumetric_fog`,
  `glowing_orbs`, `energy_fields`, `digital_grids`, `neon_marbling`, `generative`, …
- Returns `{"success": true, "video_path": "...", "video_url": "/serve_video/...", "words": N}`.
</details>

<details>
<summary><strong>3. Render a long-form 16:9 video from a script + image list</strong></summary>

```bash
curl -s -X POST http://localhost:5000/create_longform \
  -H 'Content-Type: application/json' \
  -d '{
    "brand": "shine",
    "title": "My Long-form",
    "script_text": "Full narration script here…",
    "image_urls": ["https://example.com/a.jpg", "https://example.com/b.jpg"]
  }'
```

Uses Gemini TTS (`GEMINI_API_KEY` required) and FFmpeg crossfades between images.
Returns `{"status": "ok", "video_path": "...", "duration": N}`.
</details>

<details>
<summary><strong>4. Check progress / fetch the output</strong></summary>

```bash
curl -s http://localhost:5000/render_status
curl -s http://localhost:5000/async_status            # list recent jobs
curl -s http://localhost:5000/async_status/<job_id>
curl -o out.mp4 http://localhost:5000/serve_video/<filename>
```
</details>

## 🍳 Recipes

| I want to… | How |
|---|---|
| **Automate a YouTube Shorts pipeline with n8n** | HTTP Request node → `POST /create_video_shorts` (JSON body above); use the returned `video_path`, then upload with the YouTube node. |
| **Batch-generate clips from a CSV** | Loop rows in n8n / a bash script, call `/create_video_shorts` per row with `"script"` and a unique `"seed"`. Renders are queued behind the lock. |
| **Add captions to existing footage** | Put your `.mp4` clips in `<data_dir>/clips/raw/`, send `"background_mode":"clips"`; `shorts_v8` cuts them into the vertical canvas with word-timed captions. |
| **Generate backgrounds only** | `BackgroundEngine(...).render_mp4("text", 10, "bg.mp4")` from `background_engine.py` — 17 styles, deterministic per seed. |
| **Get a public URL via Cloudflare Tunnel** | Install `cloudflared`, point a tunnel at `http://localhost:5000`, export `PUBLIC_BASE_URL=https://videos.example.com`. |

## 🧯 Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `make demo` fails with `port is already allocated` | Host port 5000 is in use. Run with another port: `PORT=5050 make demo` (compose maps `${PORT:-5000}:5000`), then check `docker compose logs engine`. |
| `render failed: TTS failed` | No voice available. Pass `voice_path` to an audio file, or set `FISH_API_KEY` / `GEMINI_API_KEY`. |
| `shorts: procedural plate failed` | `ffmpeg` missing, or data dir not writable. Docker installs ffmpeg; bare-metal needs it on `PATH`. |
| `PermissionError: '/app/shine_data'` | Bare-metal run without `/app`. Export `SHINE_DATA_DIR=$PWD/sample_assets` (and `APATHEIA_DATA_DIR`). |
| `ModuleNotFoundError: audioop` (Python 3.13+) | `pydub` needs the backport: `pip install audioop-lts`. Docker pins Python 3.11. |
| Second request returns 429 | Renders are serialized. Poll `/render_status`; if a render died, `POST /api/clear_render_lock`. |
| Captions render as `.notdef` boxes | `sample_assets/fonts/` wasn't mounted. Keep the volume `./sample_assets:/app/shine_data`. |
| `Permission denied` deleting `sample_assets/final/` | The container writes outputs as root; clean with `sudo rm -rf sample_assets/final sample_assets/cache` (or `sudo make clean`). |
| `serve_video` returns 404 | The filename is looked up in the brand's `final/` dir — use the exact basename from `video_path`. |

## ⚙️ Configuration

| Variable | Default | Purpose |
|---|---|---|
| `SHINE_DATA_DIR` | `/app/shine_data` | Writable data dir for the `shine` brand (backgrounds, music, fonts, voice, final, clips, cache) |
| `APATHEIA_DATA_DIR` | `/app/Appatheia_data` | Same, for the `apatheia` brand |
| `PUBLIC_BASE_URL` | *(empty)* | Prefix for `video_url` links in responses, e.g. `https://videos.example.com` |
| `FISH_API_KEY` | — | Fish Audio TTS |
| `FISH_VOICE_ID` | built-in | Fish Audio voice model id |
| `GEMINI_API_KEY` | — | Gemini TTS fallback (also used by `/create_longform`) |
| `GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_DRIVE_FOLDER_ID` | — | Optional Google Drive upload |
| `SHINE_PROC_SCALE` | `0.4` | Procedural plate render scale (lower = faster, softer) |

No credentials live in the source — everything optional is lazy-loaded and absent keys
simply disable that path. The test suite enforces this (`tests/test_hygiene.py`).

## 🎨 What's inside

| Path | Role |
|------|------|
| `k.py` | The engine: Flask API, brand configs, TTS pipeline, captions, effects, composition, render queue & status |
| `background_engine.py` | Procedural motion backgrounds (17 styles, deterministic per seed) |
| `shorts_v8.py` | Short-form 9:16 renderer |
| `shine/cinematic_engine/` | Effects library, clip composition, CRT/scanline screen shader |
| `sample_assets/` | Starter kit: 3 backgrounds, 1 ambient track, 4 fonts, demo voice, demo payload |
| `scripts/` | `demo.sh` (one-command demo), `make_sample_assets.py` (regenerate the starter kit) |
| `tests/` | Pytest suite — API contract, validation, config, background engine, hygiene |

## 🧪 Tests

```bash
pip install -r requirements-dev.txt
pytest        # or: make test
```

- **API contract** — `/health`, `/ping`, status aliases, dashboards, async jobs, `stop_render`
- **Validation** — blank TTS text, missing bodies, SSRF-blocked URLs, path traversal
- **Config & helpers** — brand defaults, env overrides, caching, safe filename/URL
- **Background engine** — plans, forced-style validation, deterministic frames, PNG output
- **Hygiene** — no hardcoded credentials anywhere in the source

CI runs it on every push (`.github/workflows/tests.yml`).

## 📡 API overview

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Status, available TTS engines, features |
| `GET` | `/ping` | Liveness probe |
| `POST` | `/generate_voice` | Text → TTS audio |
| `POST` | `/tts` | Alternate TTS entry point |
| `POST` | `/create_video` (alias `/create_video_ultra_premium`) | Full branded render (JSON selects text/images/style) |
| `POST` | `/create_video_shorts` | 9:16 short with captions + motion background |
| `POST` | `/create_longform` | 16:9 long-form from script + image URLs |
| `POST` | `/create_longform_premium_v2` | Long-form with the extended pipeline |
| `GET` | `/render_status`, `/status`, `/video_status` | Live render progress |
| `GET` | `/async_status/<job_id>`, `/async_status` | Job result / recent jobs |
| `POST` | `/stop_render` | Abort the running render |
| `POST` | `/render_overlay` | Render with an overlay layer |
| `POST` | `/save_image_from_url` | Download & store an image asset (SSRF-filtered) |
| `POST` | `/upload_video` | Register an uploaded video |
| `GET` | `/get_random_images` | Random images from the data dir |
| `GET` | `/serve_video/<filename>` | Serve a rendered file |
| `GET` | `/public_video/<filename>` | Serve a public file |
| `GET` | `/status_dashboard?brand=shine\|apatheia` | Built-in HTML progress dashboard |
| `GET` | `/api/status`, `/api/recent_renders`, `/api/logs` | Introspection |
| `POST` | `/api/clear_render_lock` | Clear a stuck render lock |

## 🧩 Customization

- **Brand presets**: edit the `ShineConfig` / `ApatheiaConfig` dataclasses in `k.py`
  (resolution, fonts, palette, caption styling).
- **Data layout**: `<data>/backgrounds`, `<data>/music`, `<data>/fonts`, `<data>/voice`,
  `<data>/final`, `<data>/clips/raw`, `<data>/cache`.
- **Fonts**: the sample kit bundles Montez (logo), Mileast + Caveat (captions), Fraunces
  (editorial serif). Fonts are third-party — check each upstream license before
  redistributing.
- **Assets**: everything in `sample_assets/` is procedurally generated by
  `scripts/make_sample_assets.py` — replace it with your own.

## 🤝 Contributing

PRs and issues welcome — see [CONTRIBUTING.md](CONTRIBUTING.md), the issue templates,
and [ROADMAP.md](ROADMAP.md). Good first issues: more background styles, ARM Docker
images, API client SDKs, docs examples.

## License

MIT — see [LICENSE](LICENSE).

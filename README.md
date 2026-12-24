<p align="center">
  <img src="docs/cover.png" alt="SHINE Video Engine — turn JSON into finished videos, self-hosted" width="100%">
</p>

<h1 align="center">SHINE Video Engine</h1>

<p align="center">
  <strong>Send JSON, get a finished video.</strong> A self-hosted HTTP engine that turns a script into a
  ready-to-post 9:16 clip — TTS voice-over, word-timed captions, motion backgrounds, FFmpeg encode.
  Built for creators and automators who'd rather run a 2-vCPU box / Raspberry Pi than pay per-minute video APIs.
</p>

<p align="center">
  <a href="https://github.com/Kenvuk/shine-video-engine/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/Kenvuk/shine-video-engine/actions/workflows/tests.yml/badge.svg"></a>
  <a href="https://github.com/Kenvuk/shine-video-engine/releases/tag/v1.0.1"><img alt="Release" src="https://img.shields.io/badge/release-v1.0.1-f5dc6e.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.11%20to%203.13-3776AB.svg">
  <img alt="GHCR" src="https://img.shields.io/badge/ghcr.io-multi--arch%20image-2496ED.svg">
</p>

## 🎬 Watch JSON become a video

<p align="center">
  <img src="docs/demo.gif" alt="Demo: a 15-second vertical video rendered by the engine from a JSON payload" width="320">
</p>

<p align="center">
  <a href="docs/demo.mp4"><strong>▶ 15 s demo with audio (mp4)</strong></a> · rendered by this engine from the bundled kit — no stock footage, no paid APIs
</p>

## Quick facts

| | |
|---|---|
| **License** | MIT |
| **Python** | 3.11–3.13 (Docker image pins 3.11) |
| **Image** | 676 MB, multi-arch `linux/amd64` + `linux/arm64` on GHCR |
| **First build from source** | 269 s (2-vCPU ARM64) — or skip it: `make demo` pulls the prebuilt image |
| **Demo render** | 214–287 s for a 15 s 1080×1920 clip on 2-vCPU ARM64 (cache-dependent; laptop: 238 s) |
| **`make demo`** | 6 min 40 s with prebuilt image (pull) · 5 min 37 s build-from-source — both measured on 2-vCPU ARM64 |
| **Renderer** | FFmpeg + MoviePy; H.264 + AAC; 30 fps |
| **Bundled kit** | 7 backgrounds, 3 music loops, 3 sample clips + frames, 4 fonts, demo voice, 2 payloads |

## Why SHINE

- **Self-hosted** — one Flask process + FFmpeg, no SaaS, no per-render bill.
- **Runs on a Raspberry Pi / 2-vCPU ARM64 VPS** — multi-arch image, single render lock, memory-bounded.
- **JSON in → finished 9:16 MP4 out** — voice-over, word-timed captions, procedural motion backgrounds, effects.
- **No per-render API cost** — 17 procedural background styles seeded per render, bundled CC0 sample kit.

## How it compares

| | **SHINE** | Paid video APIs | Generic OSS tooling (Remotion, FFmpeg scripts) |
|---|---|---|---|
| Cost | Free (MIT) + your server | Per render / per minute | Free, you build the pipeline |
| Runs on | Your 2-vCPU VPS / Raspberry Pi | Vendor cloud | Anywhere |
| Input → output | One JSON → finished captioned MP4 | SDK/JSON → video | Code per project |
| Built-in assets | Procedural backgrounds + bundled CC0 kit | Vendor templates | Bring your own |
| Automation | HTTP API + async status (n8n-ready) | HTTP API + webhooks | You build it |

Full table and honest trade-offs: [docs/COMPARISON.md](docs/COMPARISON.md).

## ⚡ One-command quick start

```bash
git clone https://github.com/Kenvuk/shine-video-engine.git
cd shine-video-engine
make demo
```

What `make demo` does: pulls the prebuilt multi-arch image (`docker compose pull`) → starts the
engine → waits for `/health` → `POST /create_video_shorts` with the bundled payload → prints
where the MP4 landed in `sample_assets/final/` → stops the container.

- No API keys needed — the demo voice and assets ship in `sample_assets/`.
- Port 5000 taken? `PORT=5050 make demo`.
- Render the video-clips payload instead: `make demo-clips` (uses `sample_assets/clips/raw/`).
- Want to build from source? `make demo-build` (first build 269 s on 2-vCPU ARM64, 676 MB image).
- Measured end-to-end on a 2-vCPU ARM64 VPS: **6 min 40 s** with the prebuilt image (render
  213.6 s; the rest is pulling the 676 MB image + start-up — pull time depends on your link),
  **5 min 37 s** when building from source (269 s build + 287 s render). The prebuilt image skips
  the build; it does not make the render faster. The render itself is 214–287 s for this 15 s
  clip (61 s of it bakes the procedural background plate, cached on reruns).

Prefer Docker Compose directly?

```bash
docker compose pull && docker compose up -d
curl -s -X POST http://127.0.0.1:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  --data-binary @sample_assets/demo_payload.json
```

Or run it bare-metal (Python 3.11–3.13; on 3.13+ `audioop-lts` installs automatically; Python 3.14 is not yet supported because `kokoro-onnx` pins `<3.14`):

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
- `background_mode` — `procedural` (generated), `clips` (use videos in `clips/raw/` — see the bundled `sample_assets/demo_payload_clips.json`), or `auto`.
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
| `sample_assets/` | Starter kit: 7 backgrounds, 3 music loops, 3 vertical clips + poster frames, 4 fonts, demo voice, 2 payloads — see [CREDITS.md](sample_assets/CREDITS.md) |
| `scripts/` | `demo.sh` (one-command demo), `make_sample_assets.py` (regenerate the starter kit) |
| `tests/` | Pytest suite (70 tests) — API, validation, config, background engine, assets/credits, hygiene |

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
| `GET` | `/ui` | Web UI for job monitoring and MP4 preview |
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
- **Assets & credits**: backgrounds, music, clips and poster frames are procedurally
  generated (CC0-1.0) by `scripts/make_sample_assets.py`. Full attribution and license
  table for every file: [sample_assets/CREDITS.md](sample_assets/CREDITS.md).
  Regenerate with `python scripts/make_sample_assets.py`.

## 🤝 Contributing

PRs and issues welcome — see [CONTRIBUTING.md](CONTRIBUTING.md), the issue templates,
and [ROADMAP.md](ROADMAP.md). Good first issues: more background styles, ARM Docker
images, API client SDKs, docs examples.

## License

MIT — see [LICENSE](LICENSE).

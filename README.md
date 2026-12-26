<p align="center">
  <img src="assets/hero.gif" alt="SHINE Video Engine demo: a 15-second captioned vertical video rendered from a JSON payload" width="300">
</p>

<h1 align="center">SHINE Video Engine</h1>

<p align="center">
  <strong>JSON in → captioned 9:16 MP4 out. Self-hosted, MIT licensed.</strong><br>
  Voice-over, word-timed captions and a generated motion background — from one HTTP call.
</p>

<p align="center">
  <a href="https://github.com/Kenvuk/shine-video-engine/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/Kenvuk/shine-video-engine/actions/workflows/tests.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green.svg"></a>
  <a href="docker-compose.yml"><img alt="Docker" src="https://img.shields.io/badge/docker-compose%20up-2496ED.svg"></a>
  <a href="https://github.com/codespaces/new?hide_repo_select=true&ref=main&repo=Kenvuk%2Fshine-video-engine"><img alt="Open in GitHub Codespaces" src="https://img.shields.io/badge/Codespaces-open%20in%20browser-24292F?logo=github"></a>
  <a href="docs/openapi.yaml"><img alt="OpenAPI" src="https://img.shields.io/badge/API-OpenAPI%203-6BA539.svg"></a>
</p>

<p align="center">
  <a href="examples/hero/output.mp4"><strong>▶ 15 s hero clip with audio (mp4)</strong></a> · <a href="examples/">12 examples</a> · <a href="benchmarks/README.md">benchmarks</a> · <a href="docs/comparison.md">comparison</a>
</p>

## What it is

A small self-hosted **HTTP video engine** (Flask + FFmpeg + MoviePy). Send a JSON payload —
script, optional voice file, a background choice — and get a finished 1080×1920 MP4 with
TTS voice-over, Whisper-timed captions and a procedurally generated motion background.

**For** self-hosters and automators (n8n / cron / scripts) who want captioned vertical
videos on their own hardware instead of paying per-minute video APIs. **It replaces**
per-render SaaS APIs for the "script → captioned short" use case — not a motion-design
tool (for bespoke animation, see Remotion).

## Quick start

```bash
git clone https://github.com/Kenvuk/shine-video-engine.git
cd shine-video-engine
make demo                              # pull prebuilt image → start → render demo → stop
make example SLUG=motivational-quote   # render a specific bundled example
```

- `make demo` pulls `ghcr.io/kenvuk/shine-video-engine:latest` (multi-arch amd64+arm64),
  waits for `/health`, POSTs the bundled payload and prints the output path in
  `sample_assets/final/`. No API keys — the voice and assets ship in `sample_assets/`.
- Payload aliases: `make demo JSON=examples/hero/script.json` or
  `make example SLUG=hero` (same thing).
- Port 5000 taken? `PORT=5050 make demo`. Build from source instead of pulling?
  `make demo-build`.
- **Measured** (2-vCPU ARM64 VPS): `make demo` **6 min 40 s** with the prebuilt image
  (render 213.6 s; the rest is pulling the 676 MB image) · **5 min 37 s** building from
  source (269 s build + 287 s render). Render alone is **214–287 s** for a 15 s clip
  (61 s = baking the procedural plate, cached after). The image skips the build, not the
  render. Full numbers: [benchmarks/README.md](benchmarks/README.md).

### Try it in 60 seconds (before the render finishes)

1. Click **Open in GitHub Codespaces** above (or Code → Codespaces → Create codespace).
   The `.devcontainer` installs Python deps, ffmpeg and Docker-in-Docker (~2 min first boot).
2. In the terminal:
   ```bash
   SHINE_DATA_DIR="$PWD/sample_assets" python k.py &
   curl -s http://localhost:5000/health
   ```
3. In a second terminal, fire the request — the **engine starts in seconds; the 15 s
   render itself takes ~4–5 minutes on Codespaces' 2-core machine**:
   ```bash
   curl -s -X POST http://localhost:5000/create_video_shorts \
     -H 'Content-Type: application/json' --data-binary @examples/hero/script.json
   ```
4. The JSON response has the `video_path`; download it with
   `curl -O http://localhost:5000/serve_video/<basename>`.
   Docker is available inside the codespace too: `make demo` works there.

Hosted playground: **not available** — run your own, recipe in
[docs/playground.md](docs/playground.md).

### Bare-metal (no Docker)

Python 3.11–3.13 (3.13+ installs `audioop-lts` automatically; 3.14 is not supported because
`kokoro-onnx` pins `<3.14`), ffmpeg on PATH:

```bash
pip install -r requirements.txt
export SHINE_DATA_DIR="$PWD/sample_assets"     # default data dir is /app/shine_data
python k.py                                    # http://0.0.0.0:5000
```

## Examples

12 ready-to-render payloads with rendered clips committed (11 × 10 s + hero 15 s):

| Slug | Look | Render time* | Clip |
|---|---|---|---|
| [hero](examples/hero/) | liquid-gradient plate, 15 s | 300.0 s | 1.2 MB |
| [motivational-quote](examples/motivational-quote/) | volumetric fog | 172.4 s | 461 KB |
| [product-promo](examples/product-promo/) | glowing orbs | 182.0 s | 526 KB |
| [news-recap](examples/news-recap/) | digital grid | 138.0 s | 649 KB |
| [reddit-story](examples/reddit-story/) | atmospheric light rays | 147.6 s | 482 KB |
| [faceless-explainer](examples/faceless-explainer/) | energy fields | 135.0 s | 804 KB |
| [real-estate-listing](examples/real-estate-listing/) | organic flowing shapes | 132.3 s | 509 KB |
| [recipe-card](examples/recipe-card/) | floating particles | 125.5 s | 652 KB |
| [workout-tip](examples/workout-tip/) | abstract waveforms | 122.6 s | 864 KB |
| [sale-promo](examples/sale-promo/) | neon marbling | 131.8 s | 1.3 MB |
| [language-learning](examples/language-learning/) | geometric structures | 131.0 s | 871 KB |
| [local-business-ad](examples/local-business-ad/) | fluid distortions | 114.0 s | 720 KB |

\* Measured on x86_64 — Intel i5-8265U (8 threads), 15 GB RAM, ffmpeg 7.1.5, engine
commit `4beca53`, each render run alone (sequential; contended numbers kept in
`meta.json.render_time_sec_contended`). **Committed
`output.mp4` files are re-encoded with ffmpeg (crf 30, preset slow) from the engine
render** to keep the repo small — native sizes are in each `meta.json` and disclosed in
[examples/README.md](examples/README.md). Voices: Edge-TTS `en-US-AriaNeural`
(regenerate with `scripts/generate_example_voices.py`).

More looks without scripts: [`examples/presets/`](examples/presets/) +
[docs/presets.md](docs/presets.md) (5 recipes, e.g. `make demo JSON=examples/presets/look-neon-marble.json`).

## Deploy

| Target | Config | Notes |
|---|---|---|
| Docker Compose (this repo) | [`docker-compose.yml`](docker-compose.yml) | recommended; measured |
| Render / Fly.io / Railway | [`deploy/`](deploy/README.md) | **untested blueprints** — needs ≥2 GB RAM, a volume at `/app/shine_data`, request timeout ≥10 min |
| Raspberry Pi (64-bit OS) | [deploy/README.md#raspberry-pi](deploy/README.md#raspberry-pi) | arm64 image published; **not yet measured on a physical Pi** — see below |

### Raspberry Pi

```bash
# Raspberry Pi OS 64-bit (Bookworm) + Docker + compose plugin
git clone https://github.com/Kenvuk/shine-video-engine.git && cd shine-video-engine
make demo          # pulls the arm64 image, renders 15 s, stops
```

- Tested hardware: **none yet on a physical Pi** — the only ARM64 machine measured is a
  2-vCPU Oracle Ampere A1 cloud VPS (hero clip 221 s wall; earlier 15 s runs 214–287 s).
  Pi 4/5 numbers are wanted — open an issue with your `/usr/bin/time -v` output.
- 4 GB RAM recommended (2 GB may OOM on 1080×1920); 64-bit OS required (image is linux/arm64).
- Renders are **serialized** (single lock, one at a time) and CPU-bound — think "queue
  a job and walk away". Add a heatsink/fan; sustained 100 % CPU throttles a bare Pi 4.
- `SHINE_PROC_SCALE=0.3` speeds up the procedural background bake.

## Benchmarks

Hero example (`examples/hero/script.json`, 15 s 1080×1920), measured 2026-12-25:

| Machine | Arch / CPU | Render (wall) | Native size |
|---|---|---|---|
| Laptop (this repo's dev box) | x86_64, Intel i5-8265U, 8 threads, 15 GB RAM, ffmpeg 7.1.5 | **300 s** (HTTP, bare-metal) | 13,916,640 B |
| SHINE VPS (prebuilt `ghcr:edge` image) | aarch64, 2 vCPU Oracle Ampere A1, 12 GB RAM | **221 s** HTTP (engine log 188.7 s, plate 39.1 s) | 13,979,759 B |

Earlier same-repo runs: VPS render 213.6 s (prebuilt) / 287.2 s (first run after build
path), build 269 s; x86_64 laptop 238 s. **Partial table** — only these two machines
were available; no Pi/GPU data. Details, commands and peak memory:
[benchmarks/README.md](benchmarks/README.md) · raw: [benchmarks/results.json](benchmarks/results.json).

## Integrations

curl, Python, CLI, n8n (Google Sheet → video), Make/Zapier webhook recipe, Postman,
OpenAPI spec: [docs/integrations.md](docs/integrations.md) ·
[openapi.yaml](docs/openapi.yaml) · [postman_collection.json](docs/postman_collection.json).

## Architecture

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

## API

Base URL `http://localhost:5000`. Full table below; machine-readable spec in
[docs/openapi.yaml](docs/openapi.yaml) (core 8 routes; the rest `# TODO`).

```bash
# the whole API you need for a short:
curl -s -X POST http://localhost:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  --data-binary @examples/hero/script.json
# -> {"success":true,"video_path":"/app/shine_data/final/shorts_….mp4","video_url":"/serve_video/…","words":27}

curl -s http://localhost:5000/render_status
curl -O http://localhost:5000/serve_video/shorts_….mp4
```

Payload fields (`/create_video_shorts`): `brand` (`shine` default | `soulaware`),
`script` (required; alias `text`), `voice_path` (optional audio — container data path or
relative path; otherwise TTS runs), `background_mode` (`procedural` | `clips` | `auto`),
`procedural_style` (17 styles), `pack` (effects pack, default `cinematic`), `clips_dir`,
`seed` (0 = fresh look), `seconds` (length). **Captions are a fixed brand style — there
is no caption-preset payload field** (see [docs/presets.md](docs/presets.md)).

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Status, available TTS engines, features |
| `GET` | `/ping` | Liveness probe |
| `POST` | `/generate_voice` | Text → TTS audio |
| `POST` | `/tts` | Alternate TTS entry point |
| `POST` | `/create_video` (alias `/create_video_ultra_premium`) | Same shorts renderer; requires explicit `brand` |
| `POST` | `/create_video_shorts` | 9:16 short with captions + motion background |
| `POST` | `/create_longform` | 16:9 long-form from script + image URLs (needs `GEMINI_API_KEY`) |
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
| `GET` | `/ui` | Web UI for job monitoring and MP4 preview (community PR) |
| `GET` | `/api/status`, `/api/recent_renders`, `/api/logs` | Introspection |
| `POST` | `/api/clear_render_lock` | Clear a stuck render lock |

### Long-form example

```bash
curl -s -X POST http://localhost:5000/create_longform \
  -H 'Content-Type: application/json' \
  -d '{"brand":"shine","title":"My Long-form","script_text":"Full narration…","image_urls":["https://example.com/a.jpg"]}'
```

Uses Gemini TTS (`GEMINI_API_KEY` required) and FFmpeg crossfades.

## Honest limitations

- **CPU-bound, serialized renders.** A 15 s 1080×1920 clip takes ~214–300 s on 2–8
  threads; no GPU path. Not interactive.
- **Captions are one fixed style** (Mileast, cream, orange sentence-final word). No
  caption-preset field yet — [ROADMAP](ROADMAP.md).
- **Engine default export is `crf 28 ultrafast` (~7 Mbps)** — 14–20 MB per clip. Smaller
  presets are possible but slower; a `help wanted` issue is open to tune it.
- **No hosted playground**; deploy blueprints (Render/Fly/Railway) are **untested**;
  Codespaces works for a trial.
- **Raspberry Pi not measured** — only an ARM64 cloud VPS was; Pi numbers wanted.
- **Narrow scope**: JSON → captioned short (plus a basic long-form path). For motion
  design, use Remotion etc. — see [docs/comparison.md](docs/comparison.md).

## Roadmap

See [ROADMAP.md](ROADMAP.md) — next up: caption presets, webhook on render complete,
plugin effects, prebuilt multi-arch images (done — GHCR), tuning the default encoder
preset. Non-goals: hosted SaaS, bundled stock media.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `make demo` fails with `port is already allocated` | Host port 5000 is in use. `PORT=5050 make demo`. |
| `render failed: TTS failed` | No voice available. Pass `voice_path` to an audio file, or set `FISH_API_KEY` / `GEMINI_API_KEY`. |
| `shorts: procedural plate failed` | `ffmpeg` missing, or data dir not writable. Docker installs ffmpeg; bare-metal needs it on `PATH`. |
| `PermissionError: '/app/shine_data'` | Bare-metal run without `/app`. Export `SHINE_DATA_DIR=$PWD/sample_assets`. |
| `ModuleNotFoundError: audioop` (Python 3.13+) | `pip install audioop-lts` (or use the Docker image, Python 3.11). |
| Second request returns 429 | Renders are serialized. Poll `/render_status`; if a render died, `POST /api/clear_render_lock`. |
| Captions render as `.notdef` boxes | `sample_assets/fonts/` wasn't mounted. Keep the volume `./sample_assets:/app/shine_data`. |
| `Permission denied` deleting `sample_assets/final/` | Container writes as root; `sudo rm -rf sample_assets/final sample_assets/cache`. |
| `serve_video` returns 404 | Use the exact basename from `video_path`. |

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `SHINE_DATA_DIR` | `/app/shine_data` | Writable data dir for the `shine` brand (backgrounds, music, fonts, voice, final, clips, cache) |
| `APATHEIA_DATA_DIR` | `/app/Appatheia_data` | Same, for the `apatheia` brand |
| `PUBLIC_BASE_URL` | *(empty)* | Prefix for `video_url` links, e.g. `https://videos.example.com` |
| `FISH_API_KEY` | — | Fish Audio TTS |
| `FISH_VOICE_ID` | built-in | Fish Audio voice model id |
| `GEMINI_API_KEY` | — | Gemini TTS fallback (also used by `/create_longform`) |
| `GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_DRIVE_FOLDER_ID` | — | Optional Google Drive upload |
| `SHINE_PROC_SCALE` | `0.4` | Procedural plate render scale (lower = faster, softer) |

No credentials live in the source — optional paths are lazy-loaded; `tests/test_hygiene.py`
enforces it.

## What's inside

| Path | Role |
|------|------|
| `k.py` | Engine: Flask API, brand configs, TTS pipeline, captions, effects, composition, render queue & status |
| `background_engine.py` | Procedural motion backgrounds (17 styles, deterministic per seed) |
| `shorts_v8.py` | Short-form 9:16 renderer |
| `shine/cinematic_engine/` | Effects library, clip composition, CRT/scanline shader |
| `examples/` | 12 rendered examples + 5 preset payloads — [gallery](examples/README.md) |
| `sample_assets/` | Starter kit + example voices — [CREDITS.md](sample_assets/CREDITS.md) |
| `scripts/` | `demo.sh`, `make_sample_assets.py`, `make_safe_zone.py`, `generate_example_voices.py` |
| `benchmarks/` | Measured render runs — [README](benchmarks/README.md) |
| `deploy/` | Untested Render/Fly/Railway blueprints + Pi notes — [README](deploy/README.md) |
| `docs/` | Integrations, presets, comparison, playground, repo metadata, launch drafts |
| `tests/` | Pytest suite (83 tests) — API, validation, config, background engine, assets, docs links, hygiene |

## Tests

```bash
pip install -r requirements-dev.txt
pytest        # or: make test
```

API contract · validation (SSRF, traversal) · config/env · background engine · assets &
credits coverage · README link checks · hygiene (no keys). CI (`.github/workflows/tests.yml`)
runs `pytest` + a `docker-demo` job (build → health → render → teardown) on every push;
`publish.yml` builds the multi-arch image and smoke-tests the pulled image.

## Contributing

PRs and issues welcome — [CONTRIBUTING.md](CONTRIBUTING.md) (dev setup, adding an
example, labels, Conventional Commits), issue templates (bug / feature / new example),
and [ROADMAP.md](ROADMAP.md).

### Contributors

- [@fauzanakbarwijaya](https://github.com/fauzanakbarwijaya) — `/ui` job-monitor page (PR #6)
- [@Kenvuk](https://github.com/Kenvuk) — maintainer

## License

MIT — see [LICENSE](LICENSE). Sample assets: CC0 (fonts under their upstream OFL/own
licences) — [sample_assets/CREDITS.md](sample_assets/CREDITS.md) · [assets/README.md](assets/README.md).

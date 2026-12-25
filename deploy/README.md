# Deploying SHINE on a hosted platform

> **Status: untested blueprints.** These configs were written against the platforms'
> published formats but the maintainer has **not** deployed them (no accounts). Treat
> them as a starting point and expect to adjust — open a PR with what worked.

## What the engine needs

| Resource | Why |
|---|---|
| **≥ 2 GB RAM** | A render peaks at ~1–2 GB (1080×1920 frames + Whisper base model). 512 MB plans will OOM. |
| **≥ 1 vCPU** (2 preferred) | Renders are CPU-bound: ~4–5 min for a 15 s 1080×1920 clip on 2 cores; a 1-core box will be roughly 2× slower. |
| **Persistent disk / volume** mounted at `/app/shine_data` | Fonts, voices, clips and outputs live there. On an ephemeral filesystem you must mount one (or bake assets into a custom image). |
| **Request timeout ≥ 10 min** | `POST /create_video_shorts` is synchronous. Platforms that cap requests at 30–60 s need a reverse proxy or you must call it from a worker. |
| **Single instance** | The render lock is per-process — don't scale to multiple replicas against the same volume. |

Cold start: the container boots in ~2–5 s (Flask import + effect registry); the first
request additionally loads Whisper (~2 s) and renders the procedural plate (~40–60 s,
then cached in the volume).

The bundled `sample_assets/` (fonts, voices, clips) is **not** baked into the image —
mount it or copy it onto the volume, otherwise the demo payload's `voice_path` won't
resolve (the engine will try TTS instead, which needs `FISH_API_KEY`/`GEMINI_API_KEY`).

## Render (blueprint: [`render.yaml`](render.yaml))

1. Render dashboard → **New → Blueprint** → select `Kenvuk/shine-video-engine`.
2. Render reads `deploy/render.yaml` (move/copy it to repo root if the dashboard
   requires that), creates a **Docker** web service on the `starter` plan.
3. Add a persistent disk (Render → service → Disks) mounted at `/app/shine_data`, then
   copy `sample_assets/*` into it (Render shell: `cp -r …` or a one-off deploy hook).
4. Optionally set `FISH_API_KEY` / `GEMINI_API_KEY` / `PUBLIC_BASE_URL`.
5. Health check path `/health`.

Expected: cold start a few seconds; first render ~5–8 min on 0.5–1 vCPU. Render's own
proxy may cut long HTTP requests — if the POST times out, run the render from a cron job
inside the service instead of over the public URL.

## Fly.io ([`fly.toml`](fly.toml))

```bash
fly launch --no-deploy --copy-config --config deploy/fly.toml
fly volumes create shine_data --size 1 --region iad
# copy the bundled kit onto the volume (e.g. via fly ssh sftp shell or a custom image)
fly deploy --config deploy/fly.toml
fly logs
curl https://<app>.fly.dev/health
```

Config assumes `shared-cpu-2x`, 2 GB RAM, a 1 GB volume at `/app/shine_data`,
`auto_stop_machines = "off"` (keeps the machine warm — renders take minutes). Increase
memory if a render gets OOM-killed.

## Railway ([`railway.json`](railway.json))

1. Railway → **New Project → Deploy from GitHub** → this repo.
2. Settings → Build: Dockerfile (auto-detected from `railway.json` at the repo root —
   copy it there if Railway doesn't read subfolders).
3. Variables: `SHINE_DATA_DIR=/app/shine_data`, `APATHEIA_DATA_DIR=/app/shine_data`.
4. Add a Volume mounted at `/app/shine_data` (Railway volumes are per-service).
5. Healthcheck `/health` (already in `railway.json`).

Railway's public proxy has its own request timeout; for renders over the public domain
prefer a small worker/cron inside the service that POSTs to `localhost:5000`.

## Raspberry Pi

Tested: **not yet on a physical Pi** — the only ARM64 machine measured is a 2-vCPU
ARM64 cloud VPS (Oracle Ampere A1): 213.6–287.2 s per 15 s 1080×1920 clip with the
prebuilt arm64 image. A Pi 4/5 (4 GB+) should work but expect slower encodes and plan
for cooling.

```bash
# On Raspberry Pi OS 64-bit (Bookworm) with Docker + compose plugin installed:
git clone https://github.com/Kenvuk/shine-video-engine.git
cd shine-video-engine
make demo                      # pulls the arm64 image, renders 15 s, stops
# or keep it running:
make up && curl -s http://127.0.0.1:5000/health
curl -s -X POST http://127.0.0.1:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  --data-binary @examples/hero/script.json
```

Notes: renders are serialized (one at a time) and CPU-bound — a Pi 4/5 is a
"fire-and-forget overnight" machine, not interactive. Add a heatsink/fan; sustained
100 % CPU for minutes throttles a bare Pi 4. Use a 64-bit OS (the image is
`linux/arm64`; 32-bit armv7 is not built). 4 GB RAM recommended, 2 GB may OOM on
1080×1920 renders.

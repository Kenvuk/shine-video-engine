# Launch kit

Draft posts for announcing **SHINE Video Engine** (https://github.com/Kenvuk/shine-video-engine).
Edit voice/links before posting. Attach `docs/demo.gif` or `docs/demo.mp4` where a platform needs media.

## Positioning (GitHub About / one-liner)

> Turn JSON into finished videos. Self-hosted, FFmpeg-powered, runs on a Raspberry Pi. Free alternative to paid video APIs.

Suggested topics: `video-generation`, `ffmpeg`, `flask`, `self-hosted`, `video-automation`,
`captions`, `tts`, `shorts`, `n8n`, `raspberry-pi`, `python`.

## Blog post / README announcement

**Title:** Why I built a self-hosted video engine for my ARM VPS (and you can too)

I was paying per-minute APIs to turn text into vertical videos. The renders were fine;
the bill and the queue weren't. So I moved the pipeline onto a 2-vCPU ARM box I already
had: Flask API → TTS → word-timed captions → procedural motion backgrounds → FFmpeg.

The result is **SHINE Video Engine** — one HTTP endpoint turns a JSON payload into a
ready-to-post MP4:

```bash
git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
make demo
```

Three things made it worth open-sourcing:

1. **No stock footage.** `background_engine.py` generates deterministic motion plates —
   17 styles, seeded per render — so every video is unique and there is nothing to license.
2. **Small hardware.** One render at a time behind a lock, procedural plates rendered at a
   reduced scale and cached. Measured: a 15-second 9:16 short took 3 min 58 s on a test
   laptop (40 s of that is baking the procedural plate, cached for reruns).
3. **One JSON API.** n8n, cron or a bash loop can drive it. Poll `/render_status`, fetch
   the file at `/serve_video/<name>`.

MIT licensed, tests included, Docker Compose demo included. Try it and tell me what
breaks.

## Show HN

**Title:** Show HN: SHINE – a self-hosted, HTTP-driven video engine that runs on a Raspberry Pi

Body: I got tired of per-minute video APIs, so I packaged my Python pipeline (Flask +
FFmpeg + MoviePy) as a single self-hosted engine. You send JSON — script, optional voice
file, a background style — and get a 9:16 MP4 with voice-over, animated captions and a
procedurally generated motion background. `make demo` renders a sample with bundled
assets, no API keys. Works headless; designed for 2 vCPU / ARM64. Happy to answer
questions about the render pipeline, the procedural background generator, or what broke
along the way.

## Reddit — r/selfhosted / r/homelab

**Title:** I open-sourced my self-hosted text-to-video engine (Docker, one command demo)

Body: Turns a JSON payload into a vertical video with captions, voice-over and a
generated motion background. Runs on small hardware, no paid video API. `make demo`
builds it and renders a sample video using the bundled assets. Would love feedback on
setup friction and what recipes to add next.

## Reddit — r/SideProject / r/programming

**Title:** Turn JSON into finished videos — my self-hosted FFmpeg engine is now open source

Body: Short version: HTTP API in, 1080×1920 MP4 out. Captions, TTS slot, procedural
backgrounds, 16:9 long-form mode. MIT, tests included, Docker Compose demo. Would
appreciate a star / a "this broke on my Pi" report.

## X / Twitter thread

1. I turned my 2-vCPU VPS into a video factory. Send JSON → get a finished vertical video.
   Open-sourced today: SHINE Video Engine (MIT). [demo.gif]
2. One command: `git clone … && make demo` — no API keys, no assets to bring.
   Bundled sample kit renders a 15s short with voice, captions and a generated
   motion background.
3. 17 procedural background styles, deterministic per seed. No stock footage, no licensing.
4. Built to be automated: n8n / cron / bash → `POST /create_video_shorts` → `GET /render_status`
   → `/serve_video/<file>.mp4`.
5. MIT, Pytest suite + CI, docker compose. Stars, issues and PRs welcome →
   github.com/Kenvuk/shine-video-engine

## Awesome-list PRs

- **awesome-selfhosted** (Media / Video): name "SHINE Video Engine", description
  "Turn JSON into finished videos: self-hosted video automation engine (TTS, captions,
  motion backgrounds, FFmpeg) with an HTTP API and Docker support", license MIT,
  language Python.
- **awesome-video** / **awesome-ffmpeg**: add under automation tools.
- **awesome-n8n** (community lists): add as community workflow backend.

## Verification checklist before posting

- [ ] `make demo` works on a clean clone (Docker installed)
- [ ] CI badge is green
- [ ] Repo description + topics set, social preview image uploaded
- [ ] Release `v1.0.0` published with demo mp4 attached

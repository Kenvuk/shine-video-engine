# LAUNCH — ready to paste

Everything below is final copy for the launch of **Kenvuk/shine-video-engine**. Replace
nothing; each block is self-contained. Post in the order listed in the "Order" section.

Links used throughout:

- Repo: https://github.com/Kenvuk/shine-video-engine
- Demo GIF (in README, above the fold): https://github.com/Kenvuk/shine-video-engine#-see-it-produce-a-video
- Demo video with audio (release asset): https://github.com/Kenvuk/shine-video-engine/releases/download/v1.0.1/demo.mp4
- Release: https://github.com/Kenvuk/shine-video-engine/releases/tag/v1.0.1

Verified facts you can quote: 1080×1920, 30 fps, 15.000 s, H.264 + AAC; rendered from a
JSON payload with the bundled sample kit and **no API keys**; `make demo` pulls a prebuilt
multi-arch image and runs it with Docker Compose. Timing: see the Timing note at the bottom.

---

## 1. Show HN

**Title**

```
Show HN: SHINE – a self-hosted, HTTP-driven video engine that runs on a Raspberry Pi
```

**Body**

```
I got tired of per-minute video APIs, so I packaged my Python pipeline (Flask + FFmpeg +
MoviePy) as one self-hosted engine. You send JSON — script, optional voice file, a
background style — and get a 9:16 MP4 with voice-over, word-timed captions and a
procedurally generated motion background.

  git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
  make demo

`make demo` pulls the prebuilt multi-arch Docker image (amd64 + arm64), starts the
engine, POSTs the bundled sample payload and prints the output path. No API keys: the
demo voice and assets ship in the repo.

The background engine generates deterministic motion plates (17 styles, seeded per
render), so there is no stock footage to license. Renders are serialized behind a lock so
it stays memory-bounded on small hardware (tested on a 2-vCPU ARM64 VPS).

Demo (15 s clip, with audio): https://github.com/Kenvuk/shine-video-engine/releases/download/v1.0.1/demo.mp4
Code (MIT, tests + CI): https://github.com/Kenvuk/shine-video-engine

Happy to answer questions about the render pipeline, the procedural background
generator, or what broke on the way.
```

---

## 2. r/selfhosted

**Title**

```
I open-sourced a self-hosted text-to-video engine (Docker, one-command demo, MIT)
```

**Body**

```
Turns a JSON payload into a finished vertical video — voice-over, word-timed captions,
procedurally generated motion background — on modest hardware. No paid video API, no
stock footage.

  git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
  make demo

`make demo` pulls the prebuilt multi-arch image with Docker Compose, waits for /health,
POSTs the bundled payload and prints where the MP4 landed. The bundled sample kit means
no API keys or assets are needed to try it.

- API: Flask (POST /create_video_shorts, /create_longform, /generate_voice, /render_status …)
- Render: FFmpeg + MoviePy; 1080x1920 @ 30 fps, H.264 + AAC
- Backgrounds: procedural, 17 styles, deterministic per seed
- Runs on a 2-vCPU ARM64 VPS; prebuilt amd64 + arm64 images on GHCR (Pi-class hardware)
- MIT, pytest suite + GitHub Actions CI

Demo clip: https://github.com/Kenvuk/shine-video-engine/releases/download/v1.0.1/demo.mp4
Repo: https://github.com/Kenvuk/shine-video-engine

Feedback welcome — especially setup friction and what recipes to add next.
```

---

## 3. r/SideProject

**Title**

```
Turn JSON into finished videos — my self-hosted FFmpeg engine is now open source
```

**Body**

```
Short version: HTTP API in, 1080×1920 MP4 out. Voice-over, captions, procedural motion
backgrounds, 16:9 long-form mode. MIT, tests included, Docker Compose demo included.

  git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
  make demo

Built it because per-minute video APIs got expensive for the volume I needed, and the
pipeline was simple enough to run on the 2-vCPU ARM box I already had, driven by n8n.

Demo clip with audio:
https://github.com/Kenvuk/shine-video-engine/releases/download/v1.0.1/demo.mp4

Repo:
https://github.com/Kenvuk/shine-video-engine

Would love a star, and a "this broke on my Pi" report equally.
```

---

## 4. X / Twitter thread (5 posts)

**Post 1**

```
I turned a 2-vCPU VPS into a video factory: send JSON → get a finished vertical video.

Voice-over, word-timed captions, procedural motion backgrounds, FFmpeg encode — one API.

Open-sourced it today (MIT):

https://github.com/Kenvuk/shine-video-engine

[attach docs/demo.gif]
```

**Post 2**

```
One command:

git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine && make demo

Docker Compose pulls the prebuilt image, waits for /health, POSTs the bundled payload,
prints the MP4. No API keys — the demo voice + assets ship in the repo.
```

**Post 3**

```
No stock footage. background_engine.py generates deterministic motion plates — 17 styles,
seeded per render — so every clip is unique and there's nothing to license.

Demo with audio: https://github.com/Kenvuk/shine-video-engine/releases/download/v1.0.1/demo.mp4
```

**Post 4**

```
Made to be automated: n8n / cron / bash →

POST /create_video_shorts   → job
GET  /render_status         → progress
GET  /serve_video/<file>    → .mp4

Renders are serialized behind a lock so it stays memory-safe on small machines.
```

**Post 5**

```
MIT licensed, pytest suite + CI, Docker Compose demo, roadmap + good-first issues:
https://github.com/Kenvuk/shine-video-engine

Issues and PRs welcome — tell me what breaks and what recipes to add.
```

---

## 5. awesome-selfhosted PR

**Title**

```
Add SHINE Video Engine
```

**Body**

```
Adds SHINE Video Engine — a self-hosted video automation engine (Flask + FFmpeg) that
turns JSON into finished videos with TTS voice-over, word-timed captions, procedural
motion backgrounds and async render status.

- Repo: https://github.com/Kenvuk/shine-video-engine
- Licence: MIT
- Language: Python
- Self-hosting: Docker Compose (`docker-compose.yml` + `make demo`), runs on 2-vCPU ARM64
- Demo: https://github.com/Kenvuk/shine-video-engine/releases/download/v1.0.1/demo.mp4
```

---

## 6. awesome-video / awesome-ffmpeg PR

**Title**

```
Add SHINE Video Engine (JSON → video via Flask + FFmpeg)
```

**Body**

```
Adds SHINE Video Engine under automation/pipeline tools: a self-hosted Flask HTTP API
that composes videos with FFmpeg + MoviePy — TTS voice-over, word-timed captions,
procedurally generated motion backgrounds, 9:16 shorts and 16:9 long-form.

Repo: https://github.com/Kenvuk/shine-video-engine (MIT)
```

---

## Order

1. **Day 1 morning** — Show HN (link the repo; HN doesn't embed GIFs — lead with the
   demo.mp4 link in the body). Block ~3–4 h to answer comments.
2. **Day 1 afternoon** — r/selfhosted (link the repo; Reddit renders the GIF from the
   README only if you paste the direct image link, otherwise lead with the release mp4).
3. **Day 1 evening** — X thread with `docs/demo.gif` attached to post 1.
4. **Day 2** — r/SideProject.
5. **Day 3+** — awesome-selfhosted and awesome-video/awesome-ffmpeg PRs, once there are a
   few stars/issues to show the projects are active.

## Timing note

Measured and safe to quote (2-vCPU ARM64 VPS unless noted):

- `make demo` with the prebuilt image: **6 min 40 s** end-to-end (render 213.6 s; rest is
  pulling the 676 MB image + start-up — depends on your link).
- `make demo-build` from source: **5 min 37 s** end-to-end (269 s build + 287 s render).
- Render alone: **214–287 s** for the 15 s clip (61 s = procedural plate bake, cached after).
- x86_64 laptop render: 3 min 58 s.
- Image: 676 MB, multi-arch (linux/amd64 + linux/arm64), on GHCR.

The prebuilt image skips the build, not the render — on a slow link pulling can cost as
much as building. Do not quote faster numbers than these.

## Promotion log

Fill in after each post — keep it honest so you can iterate on what worked.

| Date | Platform | URL of post | Stars | Issues | Notes |
|------|----------|-------------|-------|--------|-------|
| 2026-__-__ | Show HN | | | | |
| 2026-__-__ | r/selfhosted | | | | |
| 2026-__-__ | X thread | | | | |
| 2026-__-__ | r/SideProject | | | | |
| 2026-__-__ | awesome-selfhosted PR | | | | |
| 2026-__-__ | awesome-video PR | | | | |

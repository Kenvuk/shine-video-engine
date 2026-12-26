# r/selfhosted (draft — for maintainer review, do not post)

**Title**

```
I open-sourced a self-hosted JSON-to-video engine (Docker, MIT, 12 bundled examples)
```

**Body**

```
SHINE Video Engine turns a JSON payload into a finished vertical video: voice-over,
word-timed captions and a procedurally generated motion background, in 1080x1920.

  git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
  make demo

`make demo` pulls a prebuilt multi-arch image (amd64 + arm64) from GHCR, waits for
/health, POSTs a bundled payload and prints where the MP4 landed. The sample kit (7
backgrounds, 3 music loops, 3 clips, fonts, demo voices) is in the repo, CC0 — so it
runs with no API keys and no cloud account.

What else is in it:
- Flask REST API: POST /create_video_shorts, /create_longform, /generate_voice,
  /render_status, /serve_video/<file>; a /ui status page; OpenAPI spec + Postman
  collection.
- 12 example payloads with rendered output.mp4 in examples/ (make example SLUG=hero).
- Procedural background engine: 17 styles, seeded per render, no stock footage.
- Single render lock (one render at a time) so it stays memory-bounded; prebuilt image
  is 676 MB.
- MIT, 83 tests, GitHub Actions CI that also builds and renders a clip in Docker.

Honest limits: renders are CPU-bound — ~4-5 min for a 15 s clip on a 2-vCPU ARM64 VPS,
~3.5 min on an 8-core laptop; tested on an ARM64 VPS, Raspberry Pi is plausible but not
yet measured by me; no hosted playground.

Demo clip with audio:
https://github.com/Kenvuk/shine-video-engine/releases/download/v1.1.0/demo.mp4
Repo: https://github.com/Kenvuk/shine-video-engine

Feedback welcome — setup friction, Pi reports, n8n recipes.
```

Post as an **image/video post** with `assets/hero.gif` attached (autoplays muted in the
feed); paste the body as text. Lead with the GIF, not a bare link.

# Product Hunt (draft — for maintainer review, do not post)

**Tagline (≤ 60 chars)**

```
Turn JSON into captioned vertical videos — self-hosted
```

**Description**

```
SHINE Video Engine is an MIT-licensed, self-hosted HTTP engine that turns a JSON payload
into a finished 1080x1920 video: voice-over, word-timed captions and a procedurally
generated motion background. One command (`make demo`) pulls a prebuilt Docker image and
renders a sample clip — no API keys, no cloud account.

- 12 example payloads with rendered outputs in the repo
- 17 procedural background styles (seeded, deterministic, no stock footage)
- Flask REST API + /ui status page; OpenAPI + Postman collection
- Runs on a 2-vCPU ARM64 VPS or Raspberry Pi-class hardware (arm64 image)
- MIT licence, 78 tests, GitHub Actions CI

Honest limits: renders are CPU-bound (~4–5 min for 15 s on 2 vCPU), captions use a fixed
brand style, and there is no hosted version — it is self-hosted by design.
```

**First comment (maker)**

```
Hi! I built this because I was paying per-minute APIs to turn scripts into vertical
shorts. The pipeline is simple — TTS (or a supplied voice file) → word-timed captions →
motion background → FFmpeg — so I moved it onto a small VPS and open-sourced it.

Try it: `git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine && make demo`

I'd love feedback on: setup friction, which example use-cases to add, and Raspberry Pi
benchmarks (I don't own a Pi — numbers from your Pi would go straight into benchmarks/).
```

**Gallery assets**: `assets/hero.gif` (thumbnail / gallery GIF), `assets/hero-poster.jpg`
(poster), `assets/social-preview.png` (1280×640 share image). Topics: Developer Tools,
Open Source, Video, Self-Hosted, Artificial Intelligence.

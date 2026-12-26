# r/raspberrypi (draft — for maintainer review, do not post)

**Title**

```
Self-hosted video engine with arm64 Docker images — wants Pi benchmarks
```

**Body**

```
I built a small HTTP video engine (Flask + FFmpeg) that turns JSON into captioned
1080x1920 MP4s and published multi-arch Docker images — linux/arm64 included:

  git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
  make demo

`make demo` pulls ghcr.io/kenvuk/shine-video-engine:latest (676 MB), starts the
engine on port 5000 and renders a 15 s clip from the bundled assets (voice + generated
motion background). No API keys needed.

Measured so far only on a 2-vCPU ARM64 VPS (Oracle Ampere A1): 213-287 s for a 15 s
1080x1920 clip, single render at a time. I do NOT have a Pi to test on, so I can't tell
you Pi 4 vs Pi 5 numbers — that's exactly what I'd like from this sub.

Things to know before trying:
- 64-bit Raspberry Pi OS required (image is linux/arm64; no armv7 build).
- 4 GB RAM recommended (a render holds 1080x1920 frames + Whisper base model); 2 GB may
  OOM on 1080x1920.
- Renders are serialized and CPU-bound — think "queue one job and walk away", add
  cooling, avoid throttling.
- `SHINE_PROC_SCALE=0.3` lowers the procedural background resolution and speeds the
  plate up if you want faster renders on a Pi.

If you run it, please post: Pi model, RAM, OS, the `make example SLUG=hero` wall time,
and peak memory (`/usr/bin/time -v`). I'll put the numbers in benchmarks/ with credit.

Repo (MIT): https://github.com/Kenvuk/shine-video-engine
Demo: https://github.com/Kenvuk/shine-video-engine/releases/download/v1.1.0/demo.mp4
```

Attach `assets/hero.gif` or `examples/hero/output.mp4`.

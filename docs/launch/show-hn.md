# Show HN (draft — for maintainer review, do not post)

**Title**

```
Show HN: SHINE – self-hosted JSON-to-video engine for captioned 9:16 clips
```

**Body**

```
I got tired of per-minute video APIs for short vertical clips, so I packaged the
pipeline I was running on a 2-vCPU VPS as one self-hosted engine: Flask + FFmpeg +
MoviePy. Send JSON (script, optional voice file, a background style) and get a
1080x1920 MP4 with voice-over, word-timed captions and a procedurally generated
motion background.

  git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
  make demo          # or: make example SLUG=motivational-quote

`make demo` pulls a prebuilt multi-arch image (amd64 + arm64), starts the engine, POSTs
one of the bundled payloads and prints the output path. No API keys: the demo voice and
assets ship in the repo under CC0 (fonts excepted, OFL).

A few honest limitations:
- Renders are CPU-bound and serialized: ~4-5 min for a 15 s 1080x1920 clip on 2 vCPU,
  ~3.5 min on an 8-core laptop. No GPU path.
- Captions are a fixed brand style (no caption-preset field yet) — roadmap, not shipped.
- It is a focused JSON->shorts tool, not a motion-design toolkit; if you need bespoke
  animation, Remotion is the better tool.

What's in the repo: 12 example payloads with rendered clips in examples/, a procedural
background engine (17 styles, deterministic per seed), 78 pytest tests, CI that builds
Docker and renders a clip on every push, a /ui job monitor contributed by a community
member.

Measured numbers (2-vCPU ARM64 VPS, ffmpeg 7): 213-287 s per 15 s clip; first image
build 269 s from source, or pull the prebuilt image. Details in benchmarks/.

Demo clip (15 s, with audio):
https://github.com/Kenvuk/shine-video-engine/releases/download/v1.0.1/demo.mp4
Code (MIT): https://github.com/Kenvuk/shine-video-engine

Feedback welcome — especially on setup friction and where the time actually goes.
```

Notes for the poster: HN is text-only (no images); put the demo link first in a reply if
the post takes off. Post from your normal account, title exactly as above. Don't ask
for stars.

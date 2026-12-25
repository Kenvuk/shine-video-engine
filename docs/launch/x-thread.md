# X / Twitter thread (draft — for maintainer review, do not post)

Attach `assets/hero.gif` (or `examples/hero/output.mp4`, 1.2 MB, has audio) to post 1.

**1/8**
```
I turned a 2-vCPU VPS into a video factory: send JSON → get a finished vertical video.

Voice-over, word-timed captions, procedural motion background, FFmpeg encode — one API.

Open-sourced it (MIT): https://github.com/Kenvuk/shine-video-engine
```
[media: assets/hero.gif or examples/hero/output.mp4]

**2/8**
```
One command:

git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine && make demo

Pulls a prebuilt multi-arch image, starts the engine, POSTs a bundled payload, prints the MP4.
No API keys — the voice + assets ship with the repo.
```

**3/8**
```
12 ready examples with rendered clips in examples/:

make example SLUG=motivational-quote

Or write your own script.json — brand, script, voice_path, background_mode,
procedural_style, seed, seconds. That's the whole payload.
```

**4/8**
```
No stock footage to license. background_engine.py generates deterministic motion plates —
17 styles, seeded per render — liquid gradients, particles, volumetric fog, neon marbling…
```

**5/8**
```
Captions come from Whisper word timings, drawn in a fixed brand style (cream text,
orange on the sentence-final word). No caption-preset field yet — it's on the roadmap.

[pic: assets/safe-zone-reference.png]
```

**6/8**
```
Real numbers, not vibes:

• 15 s 1080×1920 clip: 213–287 s on 2-vCPU ARM64 VPS, 3 m 58 s on an 8-core laptop
• image: 676 MB, amd64 + arm64 on GHCR
• single render lock, memory-bounded
Everything in benchmarks/.
```

**7/8**
```
Built to be automated: n8n / cron / bash → POST /create_video_shorts → /render_status →
/serve_video/<file>. OpenAPI spec + Postman collection in docs/. A /ui job monitor landed
as the first community PR.
```

**8/8**
```
MIT, 83 tests, CI that builds Docker + renders a clip on every push, Docker Compose demo,
12 examples, roadmap + good-first issues:
https://github.com/Kenvuk/shine-video-engine

Issues and PRs welcome — tell me what breaks and what to add.
```

# How SHINE compares

Short, factual comparison. Corrections via issue/PR welcome.

| | **SHINE Video Engine** | **Paid video APIs** (e.g. per-minute render services) | **Generic OSS tooling** (Remotion, raw FFmpeg/MoviePy scripts) |
|---|---|---|---|
| Cost model | Free, MIT — you pay only for your own server | Per render / per minute | Free, but you build the pipeline |
| Where it runs | Self-hosted: Docker, 2-vCPU VPS, Raspberry Pi-class ARM64 | Vendor's cloud | Anywhere you deploy it |
| Input | One JSON payload (script, optional voice file, background choice) | JSON or SDK call | Code you write per project |
| What you get back | Finished MP4: 9:16 shorts or 16:9 long-form, TTS voice-over, word-timed captions, procedural motion backgrounds | Rendered video (features and look vary by plan) | Whatever your script produces |
| Backgrounds & assets | 17 procedurally generated motion styles, seeded per render; bundled CC0 sample kit | Templates / stock library provided by vendor | Bring your own or code it |
| Automation | HTTP API + async status, built for n8n / cron / scripts | HTTP API + webhooks | Whatever you build |
| Operational shape | One Flask process, single render lock, memory-bounded on 2 vCPU | Nothing to operate | You operate your own service |
| Best for | Self-hosters automating shorts/long-form at volume | Teams that prefer zero ops and vendor support | Teams needing full custom motion design in code |

## Honest trade-offs

- **Not a motion-design suite.** SHINE is opinionated: script + voice + captions +
  generated/staged backgrounds. For frame-perfect bespoke animation, Remotion/After
  Effects are better tools.
- **Render speed is CPU-bound.** ~287 s for a 15 s 1080×1920 clip on 2 vCPU ARM64
  (a laptop did it in 3 m 58 s). No GPU path yet (see [ROADMAP](../ROADMAP.md)).
- **Paid APIs are zero-ops.** If you don't want to run a server, a per-minute API is
  genuinely simpler — SHINE exists for people who'd rather own the box.
- **Tests and demo are real.** 70 pytest tests in CI, plus a `docker-demo` CI job that
  builds, starts, renders and tears down on every push.

## Measured numbers (this repo, 2026-12)

| Step | 2-vCPU ARM64 VPS | x86_64 laptop |
|---|---|---|
| First build from source | 269 s (676 MB image) | — |
| Render 15 s 1080×1920 clip | 214–287 s (61 s procedural plate bake, cached after; varies with whisper cache) | 238 s |
| End-to-end `make demo`, source build | 5 min 37 s (269 s build) | — |
| End-to-end `make demo`, prebuilt GHCR image | 6 min 40 s (676 MB pull + 214 s render) | — |

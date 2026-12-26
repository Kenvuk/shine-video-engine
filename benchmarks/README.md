# Benchmarks

**Partial table** — only two machines were available to the maintainer (an x86_64
laptop and a 2-vCPU ARM64 cloud VPS). No Raspberry Pi, no GPU. Raw JSON:
[`results.json`](results.json).

All runs render the **hero example** (`examples/hero/script.json`, 15 s requested,
1080×1920, procedural plate, seed 42, voice 12.4 s). "Wall" is the time a caller waits;
"render" is the engine log's own `SHORTS done` figure; "plate" is the procedural
background bake (cached afterwards in `<data>/cache/`).

| Run (date) | Machine | Arch | Command path | Output | Wall | Render | Plate | Peak RSS | Native bytes |
|---|---|---|---|---|---|---|---|---|---|
| laptop-direct (2026-12-25) | Intel i5-8265U, 8 threads, 15 GB, Debian 13, ffmpeg 7.1.5 | x86_64 | `render_shorts` called directly (bench script) | 15.10 s | **265.9 s** | 264.7 s | 48.6 s | **294 MB** | 14,002,001 |
| laptop-http (2026-12-25) | same | x86_64 | `python k.py` + `POST /create_video_shorts` | 15.00 s | **300 s** | 298.0 s | 52.5 s | not sampled | 13,916,640 |
| vps-prebuilt (2026-12-25) | Oracle Ampere A1, 2 vCPU, Ubuntu 24.04, Docker 29 | aarch64 | `docker run ghcr.io/kenvuk/shine-video-engine:edge` + POST | 15.00 s | **221 s** | 188.7 s | 39.1 s | not sampled (container) | 13,979,759 |
| vps-prebuilt demo (2026-12-23) | same VPS | aarch64 | `PORT=5050 scripts/demo.sh` (pull 676 MB + start + POST + serve) | 15.00 s | 400 s | 213.6 s | — | not sampled | 12,071,317 |
| vps-buildpath demo (2026-12-23) | same VPS | aarch64 | `BUILD=1 scripts/demo.sh` (build 269 s + render) | 15.00 s | 337 s | 287.2 s | — | not sampled | 12,071,317 |
| laptop-examples (2026-12-25) | laptop | x86_64 | 11 × 10 s examples, 2 parallel workers | 10.11 s | — | 156.2–284.0 s | — | not sampled | 2.7–19.8 MB |
| laptop-examples-sequential (2026-12-25) | laptop | x86_64 | 11 × 10 s examples, one at a time | 10.11 s | — | 114.0–182.0 s | — | not sampled | 2.75–19.9 MB |

Engine commit for the 2026-12-25 runs: `4beca53`. Image for `vps-prebuilt`:
`ghcr.io/kenvuk/shine-video-engine:edge` (built from `bd7594a`).

## Observations

- **~4–5 min per 15 s 1080×1920 clip on 2–8 threads.** The ARM64 2-vCPU VPS was
  *faster* than the 2018 laptop here (188.7 s vs 264.7 s render) — the laptop is a
  4-core/8-thread U-series chip; the Ampere core is strong for this integer/encode work.
- **The procedural plate bake (~40–52 s) is cached** per (style, seed, script) under
  `<data>/cache/procedural-backgrounds/` — reruns skip it.
- **Peak memory is modest**: 294 MB RSS for the direct hero render on the laptop. A
  container on a 1 GB instance is tight but plausible; 2 GB is comfortable.
- **Export bitrate dominates file size**: engine default `crf 28 ultrafast` gave
  13.9–20 MB for 10–15 s clips (content-dependent). A `crf 30 slow` re-encode gave
  0.47–1.35 MB — see `examples/README.md` for the disclosure and the open issue to tune
  the default preset.
- **End-to-end `make demo`** adds image-pull / build time to the render: 400 s (pull)
  and 337 s (source build) on 2-vCPU ARM64 on 2026-12-23; on a fast link the pull is
  negligible and the demo is ~render time + a few seconds.

## Reproduce

```bash
# Docker path (prebuilt image), 2-vCPU ARM64 VPS or any machine:
make up PORT=5050
/usr/bin/time -v curl -sS -X POST http://127.0.0.1:5050/create_video_shorts \
  -H 'Content-Type: application/json' --data-binary @examples/hero/script.json

# Bare-metal, direct render path with peak RSS (the script committed in this repo —
# imports the engine in-process, renders examples/<slug>/script.json to ./bench_out/):
python scripts/bench_hero.py            # hero example; or: python scripts/bench_hero.py sale-promo

# HTTP path (what a caller waits on):
SHINE_DATA_DIR=$PWD/sample_assets python k.py &
/usr/bin/time -v curl -sS -X POST http://127.0.0.1:5000/create_video_shorts \
  -H 'Content-Type: application/json' --data-binary @examples/hero/script.json
```

To add your machine: open an issue/PR with the table row — hardware, arch, OS, engine
commit, command, duration, wall time, peak RSS (`/usr/bin/time -v`), exit code.

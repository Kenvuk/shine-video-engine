# Release checklist

Use before tagging or announcing a release. Run on a machine with Docker installed.

## Automated

Push to `main` / open a PR and confirm both CI jobs are green:

1. `pytest` — installs `requirements-dev.txt` and runs the test suite (Python 3.11).
2. `docker-demo` — builds the Docker image, starts the engine via `docker compose`,
   waits for `/health`, POSTs `sample_assets/demo_payload.json` to `/create_video_shorts`,
   asserts `"success": true`, and tears the stack down.

## Manual smoke (clean clone, Docker available)

```bash
git clone https://github.com/Kenvuk/shine-video-engine.git
cd shine-video-engine
make demo
```

- [ ] Image builds with no manual steps (note build time and arch: `uname -m`).
- [ ] `http://127.0.0.1:5000/health` returns 200 before the POST.
- [ ] `POST /create_video_shorts` returns `"success": true` and a `video_path`.
- [ ] The printed file exists under `sample_assets/final/`; `ffprobe` shows
  `1080×1920`, `30 fps`, ~15 s, H.264 + AAC.
- [ ] `docker compose ps` shows the container healthy; `demo.sh` stops it on exit
  (or `KEEP=1` leaves it running).
- [ ] `docker compose down -v --remove-orphans` leaves nothing behind.

## Docs & repo hygiene

- [ ] README timing matches the measured run (state machine + arch).
- [ ] README media (`docs/cover.png`, `docs/demo.gif`, `docs/demo.mp4`) render on github.com.
- [ ] `tests/test_hygiene.py` and `tests/test_docs_assets.py` pass (no keys, no broken media/links).
- [ ] `grep -rn "mrsalih\|/home/" --exclude-dir=.git .` returns nothing.
- [ ] Release notes list verified specs only; asset checksum matches `docs/demo.mp4`.

# Contributing to SHINE Video Engine

Thanks for wanting to help! Issues, docs fixes, new background styles and example
payloads are all welcome.

## Dev setup

```bash
git clone https://github.com/Kenvuk/shine-video-engine.git
cd shine-video-engine
python -m venv .venv && source .venv/bin/activate

pip install -r requirements-dev.txt

# ffmpeg is required for any render test
ffmpeg -version

# point the engine at the bundled sample kit so it runs without /app
export SHINE_DATA_DIR="$PWD/sample_assets"
export APATHEIA_DATA_DIR="$PWD/sample_assets"
```

Run the engine:

```bash
python k.py          # http://0.0.0.0:5000
curl http://localhost:5000/health
```

Or with Docker:

```bash
make demo            # build → start → render the bundled demo → stop
make up              # just start it
```

## Run the tests

```bash
pytest -q            # or: make test
```

- Tests must not call paid APIs, download models, or write outside `tmp_path` / `/tmp`.
- `tests/test_hygiene.py` fails if a credential-looking string is committed — keep keys
  in environment variables.
- Python 3.11–3.13 (CI runs 3.11). Python 3.14 is not yet supported (`kokoro-onnx` pins <3.14).

## Full Docker smoke test

CI runs the Docker demo automatically (`.github/workflows/tests.yml` → `docker-demo`).
To run the same check by hand before a release, follow [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md).

## Profile a render

```bash
time curl -s -X POST http://localhost:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  -d @sample_assets/demo_payload.json
```

Render time scales with `seconds`, the procedural `SHINE_PROC_SCALE`, and resolution.
The procedural plate is cached under `<data>/cache/procedural-backgrounds/` after the
first run.

## Submitting a PR

1. Fork, branch from `main` (`feat/…`, `fix/…`, `docs/…`).
2. Keep changes focused; include a test for behaviour changes.
3. Run `pytest -q` and paste the summary in the PR description.
4. Describe **what changed, why, and how you verified it** — screenshots/frames help
   for anything visual.
5. Never commit keys, tokens, personal domains, or customer media.

## Reporting bugs

Open an issue with the **Bug report** template — include your OS/Python/Docker version,
the endpoint, the exact JSON payload (redact secrets), and the relevant log lines
(`docker compose logs engine`).

## Good first issues

- Add a new procedural style to `background_engine.py` (and a frame test).
- Publish ARM64/ARMv7 Docker images.
- A minimal Python/JS client for the API.
- More README recipes (CapCut-style captions, multi-language TTS, etc.).
- `docker-compose.override.yml` examples for n8n.

## Code style

- Python: keep the existing style (PEP 8-ish, type hints on new functions, docstrings on
  public functions).
- No new mandatory dependency without discussion — optional features must import lazily.

## Security

Please report vulnerabilities privately via GitHub Security Advisories rather than a
public issue.

# Contributing to SHINE Video Engine

Thanks for wanting to help! Issues, docs fixes, new backgrounds, example payloads and
integration recipes are all welcome.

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
# optional — only if you touch the apatheia brand (must differ from SHINE_DATA_DIR):
# export APATHEIA_DATA_DIR="$PWD/sample_assets_apatheia"
```

Run the engine:

```bash
python k.py          # http://0.0.0.0:5000
curl http://localhost:5000/health
```

Or with Docker:

```bash
make demo            # pull image → start → render bundled demo → stop
make example SLUG=hero
make up              # just start it
```

Codespaces users: open the repo with **Code → Codespaces → Create codespace** — the
`.devcontainer/` installs Python deps + ffmpeg + Docker-in-Docker.

## Run the tests

```bash
pytest -q            # or: make test
```

- Tests must not call paid APIs, download models, or write outside `tmp_path` / `/tmp`.
- `tests/test_hygiene.py` fails if a credential-looking string is committed — keep keys
  in environment variables. `tests/test_assets.py` enforces `sample_assets/CREDITS.md`
  coverage.
- Python 3.11–3.13 (CI runs 3.11). Python 3.14 is not yet supported (`kokoro-onnx` pins <3.14).

## Full Docker smoke test

CI runs the Docker demo automatically (`.github/workflows/tests.yml` → `docker-demo`),
and `publish.yml` smoke-tests the pulled GHCR image. To run the same check by hand
before a release, follow [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md).

## Profile a render

```bash
time curl -s -X POST http://localhost:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  -d @sample_assets/demo_payload.json
```

Render time scales with `seconds`, the procedural `SHINE_PROC_SCALE`, and resolution.
The procedural plate is cached under `<data>/cache/procedural-backgrounds/` after the
first run.

## Adding an example

New examples go in **`examples/<slug>/`** (kebab-case slug) with exactly these files:

| File | Rules |
|---|---|
| `script.json` | valid payload for `POST /create_video_shorts`, **documented fields only** (`brand`, `script`, `voice_path`, `background_mode`, `procedural_style`, `pack`, `seed`, `seconds`). `voice_path` must be `/app/shine_data/voice/examples/<slug>.mp3` |
| `output.mp4` | rendered by the engine; **≤ 2 MB** committed size. If you re-encoded the engine output (see below), say so in `README.md` + `meta.json` |
| `README.md` | title, one-line description, exact command (`make example SLUG=<slug>`), render time, hardware/arch, caption style used, notes |
| `meta.json` | `slug`, `title`, `duration_sec`, `render_time_sec`, `render_bytes_native`, `committed_bytes`, `output_note`, `hardware`, `engine_commit`, `voice_source`, `caption_preset`, `background_preset` |

Voice: generate with `python scripts/generate_example_voices.py <slug>` (Edge-TTS
`en-US-AriaNeural`, free, needs network) — the command is reproducible and the source is
credited in `sample_assets/CREDITS.md`. Commit the voice in
`sample_assets/voice/examples/<slug>.mp3`.

Sizes: the engine's default export is ~7 Mbps (fast `ultrafast` preset); a 15 s clip is
~14 MB. Examples commit an ffmpeg re-encode (`libx264 crf 30 preset slow +faststart`)
and record the native bytes in `meta.json.render_bytes_native` — disclose it, don't hide
it. See existing `examples/*/meta.json` for the exact wording.

**Test**: `make example SLUG=<slug>` (Docker) must render it end-to-end; then add a row
to `examples/README.md` and open a PR using the **New example** issue/PR checklist.

## Submitting a PR

1. Fork, branch from `main` (`feat/…`, `fix/…`, `docs/…`, `examples/…`).
2. Commits use [Conventional Commits](https://www.conventionalcommits.org/) —
   `feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:` (scope optional).
3. Keep changes focused; include a test for behaviour changes.
4. Run `pytest -q` and paste the summary in the PR description (use the PR template).
5. Describe **what changed, why, and how you verified it** — screenshots/frames help
   for anything visual.
6. Never commit keys, tokens, personal domains, or customer media. New media must be
   CC0/original or clearly licensed.

## Labels

Used on issues to route work:

| Label | Meaning |
|---|---|
| `good first issue` | Small, well-scoped, no deep engine knowledge needed — start here |
| `help wanted` | Maintainer wants a contributor to pick it up |
| `example` | New example payload for the gallery |
| `docs` | Documentation, README, presets, integrations |
| `bug` | Something is broken / renders wrong |

## Reporting bugs

Open an issue with the **Bug report** form — include your OS/Python/Docker version,
the endpoint, the exact JSON payload (redact secrets), and the relevant log lines
(`docker compose logs engine`).

## Good first issues

- Add a new procedural style to `background_engine.py` (and a frame test).
- A minimal Python/JS client for the API.
- More recipes in `docs/integrations.md` (CapCut-style captions, multi-language TTS).
- **Tune the default export preset**: engine default is crf 28 `ultrafast` (~7.4 Mbps
  for 1080×1920). Try crf 23–26 `slow` — outputs shrink ~6× at the cost of slower
  encode. Needs a benchmark on a Pi before changing the default.
- More `examples/` entries (see *Adding an example*).

## Code style

- Python: keep the existing style (PEP 8-ish, type hints on new functions, docstrings on
  public functions).
- No new mandatory dependency without discussion — optional features must import lazily.
- Don't change the public HTTP API paths or request/response shapes without a deprecation
  note; the render lock is deliberately single-job.

## Security

Please report vulnerabilities privately via GitHub Security Advisories rather than a
public issue.

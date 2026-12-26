# Changelog

All notable changes to SHINE Video Engine. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow the GitHub
releases/tags.

## v1.1.0 — 2026-12-26

Docs, examples and packaging release. **One engine change**, listed first because it is
what makes bare-metal and Docker share a single `script.json`:

### Fixed
- `k.py`: payload `voice_path` now resolves container paths (`/app/shine_data/…`) and
  relative paths against the configured data dir (`SHINE_DATA_DIR` / `APATHEIA_DATA_DIR`)
  when the literal path does not exist (`_resolve_data_path`). Previously the same
  payload only worked inside the Docker layout. 4 unit tests.

### Added
- `examples/` — 12 self-contained example payloads (`script.json`) with rendered
  `output.mp4`, per-example `README.md` + `meta.json`; gallery in `examples/README.md`
- `examples/presets/` — 5 look-recipe payloads + `docs/presets.md`; safe-zone reference
  image `assets/safe-zone-reference.png`
- `make example SLUG=<slug>` and `JSON=` / `PAYLOAD=` payload aliases on `make demo`
- `scripts/generate_example_voices.py` (Edge-TTS), `scripts/make_safe_zone.py`,
  `scripts/validate_examples.py`, `scripts/bench_hero.py`
- `.devcontainer/` (Codespaces), "Try it in 60 seconds" README section
- `deploy/` — untested Render / Fly.io / Railway blueprints + Raspberry Pi notes
- `docs/integrations.md`, `docs/openapi.yaml`, `docs/postman_collection.json`
- `docs/comparison.md` (competitor table + break-even), `benchmarks/` (measured runs,
  two machines, partial)
- `docs/launch/` — launch copy drafts (Show HN, Reddit ×3, Product Hunt, X thread,
  screen-recording script); `docs/LAUNCH_READY.md` is now the index/checklist
- `assets/` — hero GIF/poster + social preview image; `CHANGELOG.md`,
  `docs/repo-metadata.md`, issue template `new_example.yml`

### Changed
- README restructured (hero → quick start → examples → deploy/Pi → benchmarks →
  integrations → architecture → honest limitations → roadmap → contributing/contributors)
- `CONTRIBUTING.md` — dev setup, examples rules (≤ 2 MB, disclosure), labels, PR checklist
- Repo topics: 20 applied (superset of the 10 recommended); release badge → v1.1.0

## v1.0.1 — 2026-12-23

### Added
- Prebuilt multi-arch Docker images on GHCR (`ghcr.io/kenvuk/shine-video-engine:latest`,
  `:1.0.1`, `:1.0`, `:edge`), `publish` workflow with multi-arch build + pulled-image smoke test
- `docker-compose.yml` defaults to the prebuilt image; `make demo` pulls, `make demo-build` builds
- Sample kit expanded: 7 backgrounds, 3 music loops, 3 vertical clips + poster frames,
  `sample_assets/CREDITS.md`, `demo_payload_clips.json`
- README quick-facts box + comparison table, `docs/COMPARISON.md`
- `PORT` override for compose (`PORT=5050 make demo`)

### Fixed
- `shorts_v8.py` default clips dir derived from data dir; missing clips dir no longer crashes
- `_safe_filename` strips Windows separators; `/api/status` uses the configured data dir
- `.gitignore` no longer excludes sample clips; CI adds `docker-demo` job

## v1.0.0 — 2026-12-22

### Added
- Initial public release: Flask HTTP video engine (`k.py`), procedural background engine,
  9:16 `shorts_v8.py` renderer, vendored `shine/cinematic_engine` (effects, CRT shader)
- Bundled sample kit (3 backgrounds, 1 music loop, fonts, demo voice, demo payload)
- Docker Compose demo, Makefile, `scripts/demo.sh`, 62→74 pytest tests, GitHub Actions CI
- Docs: README, CONTRIBUTING, ROADMAP, issue/PR templates, cover + demo GIF/MP4

### Fixed (during release verification)
- Demo media/voices were hidden by `.gitignore` → tracked + covered by tests
- Mermaid diagram syntax → plain quoted labels so GitHub renders it
- Hardcoded tunnel hostname and personal paths removed; `PUBLIC_BASE_URL`, data-dir env overrides added

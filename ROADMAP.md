# Roadmap

What's shipped, what's next, and what we'd love help with. Discuss or propose items in
GitHub Issues — reactions/👍 on issues helps prioritise.

## Shipped

- [x] Flask HTTP API for TTS, shorts (9:16) and long-form (16:9) renders
- [x] Procedural motion background engine (17 styles, deterministic seeds)
- [x] Word-timed captions + CRT/scanline screen shader
- [x] One-command Docker Compose demo with bundled sample assets
- [x] Pytest suite + GitHub Actions CI
- [x] Configurable data dirs (`SHINE_DATA_DIR` / `APATHEIA_DATA_DIR`) and `PUBLIC_BASE_URL`

## Next

- [ ] **Web UI for job monitoring** — live queue, progress bar, preview player, download
- [ ] **Prebuilt images** on GHCR for `linux/amd64` and `linux/arm64` (Raspberry Pi)
- [ ] **Plugin system for custom effects** — drop a Python module in `plugins/`, select by name in the payload
- [ ] **Caption presets** — karaoke highlight, word-pop, block captions as payload options
- [ ] **Kubernetes / Helm chart** for multi-instance deployments with a shared queue
- [ ] **TTS plugin interface** — document + example adapter (espeak/Coqui/OpenAI-compatible)
- [ ] **Webhook on render complete** — `callback_url` in the payload
- [ ] **Client SDKs** — Python and TypeScript thin wrappers

## Later / exploring

- [ ] Multi-language caption translation (currently experimental)
- [ ] GPU render path (NVENC) for faster encodes
- [ ] Asset library UI for backgrounds, music and fonts
- [ ] Prometheus metrics endpoint (`/metrics`)

## Non-goals

- Hosted SaaS — this project is self-hosted by design.
- Bundling stock footage or copyrighted music.
- Rewriting the renderer in another language.

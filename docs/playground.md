# Hosted playground (community) — not yet available

There is **no official hosted playground** for SHINE Video Engine, and none is planned by
the maintainer (renders are CPU-heavy and cost real money to host; the project is
self-hosted by design).

If you'd like to run a community playground, this is what it takes:

## Requirements

- **A box with ≥ 2 vCPU / 2–4 GB RAM** and Docker — the same engine image works
  (`ghcr.io/kenvuk/shine-video-engine:latest`).
- **A public HTTPS endpoint** — Cloudflare Tunnel (`cloudflared tunnel --url
  http://localhost:5000`), Fly.io, Render or a VPS reverse proxy. Set
  `PUBLIC_BASE_URL=https://playground.example.com` so API responses return usable URLs.
- **A queue / rate limit in front.** Renders are serialized (HTTP 429 when busy) and
  take minutes; a playground must cap one render per user/IP and show a "busy" state.
  A tiny reverse proxy that returns 429 when `/create_video_shorts` is already in flight
  is enough.
- **A TTS decision.** The bundled payloads use shipped voice files (no key needed). If
  you accept free-form text in a playground, set `FISH_API_KEY` or `GEMINI_API_KEY`
  on the engine — and put a daily cap on your account.
- **Cleanup.** Rendered files pile up in `<data>/final/`; cron a `find -mtime +1 -delete`
  (or `make clean` equivalent) and cap disk.

## Minimal recipe (cloudflared + nginx 429 guard)

```bash
make up                                  # engine on :5000
cloudflared tunnel --url http://localhost:5000   # quick public URL
```

Then put a small nginx in front that allows one `POST /create_video_shorts` at a time
(limit_req / proxy_cache_lock) and forwards everything else to `:5000`. Swap
`create_video_shorts` for a paywalled route or an allow-list of payloads if you want to
control what visitors can render.

## Safety notes

- Do **not** expose `/upload_video`, `/save_image_from_url`, `/render_overlay`,
  `/api/logs` or `/api/clear_render_lock` on a public playground — restrict to
  `/create_video_shorts`, `/render_status`, `/serve_video/*`, `/health`.
- `voice_path` accepts paths inside the data dir — on a shared playground, pre-approve
  payloads or pin the voice to the shipped demo voice.

If you host one, open a PR adding the link here and to the README.

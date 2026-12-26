# Launch — index & checklist

**Single source of truth for launch copy is [`docs/launch/`](launch/).** This file is the
order of operations and the pre-post checklist — it does not duplicate the copy.

Canonical links (v1.1.0):

- Repo: https://github.com/Kenvuk/shine-video-engine
- Demo video with audio (release asset): https://github.com/Kenvuk/shine-video-engine/releases/download/v1.1.0/demo.mp4
- Release: https://github.com/Kenvuk/shine-video-engine/releases/tag/v1.1.0
- Demo GIF (README above the fold): https://github.com/Kenvuk/shine-video-engine/blob/main/assets/hero.gif
- Examples gallery: https://github.com/Kenvuk/shine-video-engine/tree/main/examples

## Copy (paste from these files)

| Platform | File | Media to attach |
|---|---|---|
| Hacker News (Show HN) | [`launch/show-hn.md`](launch/show-hn.md) | none (text-only; demo.mp4 link is in the body) |
| r/selfhosted | [`launch/reddit-selfhosted.md`](launch/reddit-selfhosted.md) | `assets/hero.gif` (or `examples/hero/output.mp4`) |
| r/raspberrypi | [`launch/reddit-raspberrypi.md`](launch/reddit-raspberrypi.md) | `assets/hero.gif` |
| r/n8n | [`launch/reddit-n8n.md`](launch/reddit-n8n.md) | optional screenshot of your n8n workflow |
| Product Hunt | [`launch/product-hunt.md`](launch/product-hunt.md) | gallery: `assets/hero.gif`, `assets/hero-poster.jpg`, `assets/social-preview.png` |
| X thread | [`launch/x-thread.md`](launch/x-thread.md) | `assets/hero.gif` or `examples/hero/output.mp4` on post 1 |
| Screen recording (30 s) | [`launch/screen-recording-script.md`](launch/screen-recording-script.md) | — |

Older drafts for r/SideProject and the awesome-list PRs are still in
[`LAUNCH_READY.md` history](https://github.com/Kenvuk/shine-video-engine/commits/main/docs/LAUNCH_READY.md)
— not duplicated here; rewrite from `show-hn.md` if needed.

## Order

1. **Day 1 morning** — Show HN (from `launch/show-hn.md`). Block ~3–4 h to answer comments.
2. **Day 1 afternoon** — r/selfhosted (media post with `assets/hero.gif`).
3. **Day 1 evening** — X thread (media on post 1).
4. **Day 2** — r/SideProject + r/raspberrypi (asks for Pi numbers) + r/n8n.
5. **Day 3+** — awesome-selfhosted / awesome-video PRs once there are stars/issues.

Don't ask for stars in HN bodies; don't cross-post the same link to multiple subreddits
in the same hour.

## Pre-post checklist

- [ ] Repo **Social preview** uploaded: `assets/social-preview.png`
      (Settings → General → Social preview — manual, see [repo-metadata.md](repo-metadata.md))
- [ ] Release `v1.1.0` is "latest" and the `demo.mp4` asset downloads (HTTP 200)
- [ ] CI green on the tag commit (pytest · docker-demo · publish)
- [ ] README hero GIF + badges render on github.com
- [ ] Copy in `docs/launch/*` has the v1.1.0 links (grep for `v1.0`)
- [ ] Timing claims match [`benchmarks/README.md`](../benchmarks/README.md) — do not quote faster

## Timing — safe to quote (measured, 2-vCPU ARM64 VPS / Intel i5-8265U laptop)

- 15 s 1080×1920 clip: **156–300 s** depending on machine & cache (VPS hero 221 s HTTP,
  engine 188.7 s; laptop hero 265.9 s direct, 300 s HTTP; 10 s examples 156–284 s)
- `make demo` end-to-end: **400 s** prebuilt pull path / **337 s** source-build path (VPS)
- Image: 676 MB, multi-arch amd64 + arm64 on GHCR; first build 269 s

## Promotion log

| Date | Platform | URL of post | Stars | Issues | Notes |
|------|----------|-------------|-------|--------|-------|
| 2026-__-__ | Show HN | | | | |
| 2026-__-__ | r/selfhosted | | | | |
| 2026-__-__ | X thread | | | | |
| 2026-__-__ | r/SideProject | | | | |
| 2026-__-__ | r/raspberrypi | | | | |
| 2026-__-__ | r/n8n | | | | |
| 2026-__-__ | Product Hunt | | | | |

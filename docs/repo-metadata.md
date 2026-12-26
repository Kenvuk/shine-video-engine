# Repo metadata — what is applied and what remains manual

Applied values for discoverability. Topics + description are set via the GitHub API
(`PUT /repos/Kenvuk/shine-video-engine/topics`, `PATCH /repos/...`); the **social
preview** can only be uploaded in the web UI.

## About / description (applied)

```
Self-hosted JSON-to-video engine: send JSON, get a finished captioned 9:16 MP4 — runs on a Raspberry Pi. Free alternative to paid video APIs.
```

## Topics — applied: 20 (superset of the 10 recommended)

GitHub caps topics at 20. The current list keeps **all 10 recommended topics** and
fills the remaining 10 slots with the highest-search-volume extras:

Recommended 10 (all present):
```
video-generation  ffmpeg  tts  captions  self-hosted
raspberry-pi  json-to-video  faceless-video  text-to-video  vertical-video
```

Extra 10 (applied):
```
shorts  youtube-shorts  tiktok  n8n  docker
flask  python  video-api  openai-whisper  programmatic-video
```

Full applied list (20):
```
captions  docker  faceless-video  ffmpeg  flask  json-to-video  n8n
openai-whisper  programmatic-video  python  raspberry-pi  self-hosted  shorts
text-to-video  tiktok  tts  vertical-video  video-api  video-generation
youtube-shorts
```

Dropped to fit the 20-topic cap when the recommended list was folded in: `arm64`,
`reels`, `content-automation`, `automation` (covered by raspberry-pi/docker,
shorts/tiktok/youtube-shorts, programmatic-video/video-api, n8n).

## Social preview — manual (one-time)

Upload **`assets/social-preview.png`** (1280×640) in
**Settings → General → Social preview**. That is the image shown when the repo link is
shared on X / Hacker News / Reddit / Slack. GitHub has no API for it.

(The README above-the-fold banner is `assets/hero.gif`; `docs/cover.png` is the older
banner kept in the repo.)

## Labels used by the contribution funnel

Applied: `good first issue`, `help wanted`, `bug`, `enhancement`, `documentation`,
`example` — see [CONTRIBUTING.md](../CONTRIBUTING.md#labels).

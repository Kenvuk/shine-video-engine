# Repo metadata — apply manually in GitHub settings

These are the values chosen for discoverability. Some (topics, description, social
preview) can only be set in the GitHub web UI (Settings) or via the API with a token
that has `repo` + `packages` scopes.

## About / description

```
Self-hosted JSON-to-video engine: send JSON, get a finished captioned 9:16 MP4 — runs on a Raspberry Pi. Free alternative to paid video APIs.
```

## Topics (20 — GitHub's current maximum)

Requested list (10 core):

```
video-generation  ffmpeg  tts  captions  self-hosted
raspberry-pi  json-to-video  faceless-video  text-to-video  vertical-video
```

Currently applied on the repo (20, from the v1.0.1 release):

```
ffmpeg  video-generation  shorts  youtube-shorts  tiktok  programmatic-video
self-hosted  n8n  arm64  raspberry-pi  docker  flask  python  text-to-video
video-api  content-automation  reels  openai-whisper  automation  captions
```

To apply the requested 10 instead, replace the topic list in
**Settings → Topics** (or `PUT /repos/Kenvuk/shine-video-engine/topics`).

## Social preview

Upload **`assets/social-preview.png`** (1280×640) in
**Settings → General → Social preview**. That is the image shown when the repo link is
shared on X / Hacker News / Reddit / Slack.

(The README above-the-fold banner is `docs/cover.png`; the social preview is a separate
upload — GitHub has no API for it.)

## Labels used by the contribution funnel

`good first issue`, `help wanted`, `example`, `docs`, `bug`, `enhancement` — see
[CONTRIBUTING.md](../CONTRIBUTING.md#labels).

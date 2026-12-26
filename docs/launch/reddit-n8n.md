# r/n8n (draft — for maintainer review, do not post)

**Title**

```
Self-hosted video-render API you can call from n8n (JSON in → captioned MP4 out)
```

**Body**

```
I run an n8n workflow that produces short vertical videos, and I open-sourced the engine
behind it as SHINE Video Engine (MIT). Figured this sub might find the pattern useful.

  POST http://<engine>:5000/create_video_shorts
  {"brand":"shine","script":"...","voice_path":"/app/shine_data/voice/examples/hero.mp3",
   "background_mode":"procedural","procedural_style":"liquid_gradients","seconds":15}

Response: {"success":true,"video_path":".../shorts_xxx.mp4","video_url":"/serve_video/…"}
GET /render_status → percent_complete + ETA; GET /serve_video/<file> → the MP4.

n8n pattern: Google Sheets trigger → HTTP Request (POST /create_video_shorts, timeout set
to 15 minutes) → HTTP Request (GET /serve_video/<basename>, response = file) →
YouTube/Drive node → Sheets update row. The engine serializes renders with a single
lock, so a second concurrent request gets HTTP 429 — in n8n either let the request wait
or loop with Wait → GET /render_status.

Try it:
  git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine
  make demo        # pulls a prebuilt image, starts the engine, renders a 15 s sample

No API keys for the demo (voice + assets bundled, CC0). Renders are CPU-bound: ~4-5 min
for 15 s on 2 vCPU (ARM64 VPS), ~3.5 min on an 8-core laptop. There's a /ui status page
and an OpenAPI spec + Postman collection in docs/.

If you build a workflow, I'd love a screenshot/JSON export to link from docs/integrations.md.

Repo: https://github.com/Kenvuk/shine-video-engine
Demo: https://github.com/Kenvuk/shine-video-engine/releases/download/v1.1.0/demo.mp4
```

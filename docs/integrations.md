# Integrations

Everything talks to the engine over plain HTTP JSON. Base URL `http://localhost:5000`
(or your `$PUBLIC_BASE_URL` when behind a tunnel). Machine-readable spec:
[`openapi.yaml`](openapi.yaml) · Postman collection:
[`postman_collection.json`](postman_collection.json).

> Renders are synchronous on `/create_video_shorts` — expect the request to take minutes
> (214–287 s for 15 s on a 2-vCPU ARM64 VPS). Set client timeouts ≥ 600 s.

## curl

```bash
# 1) render a bundled example (payload in examples/hero/script.json)
curl -sS -X POST http://localhost:5000/create_video_shorts \
  -H 'Content-Type: application/json' \
  --data-binary @examples/hero/script.json
# -> {"success":true,"video_path":"/app/shine_data/final/shorts_….mp4","video_url":"/serve_video/shorts_….mp4",…}

# 2) check status / progress
curl -s http://localhost:5000/render_status

# 3) download the result (use the basename from video_path)
curl -sO http://localhost:5000/serve_video/shorts_….mp4
```

## Python

```python
import requests

BASE = "http://localhost:5000"
payload = {                       # see examples/hero/script.json for all fields
    "brand": "shine",
    "script": "Send JSON. Get a finished vertical video.",
    "voice_path": "/app/shine_data/voice/examples/hero.mp3",
    "background_mode": "procedural",
    "procedural_style": "liquid_gradients",
    "seed": 42,
    "seconds": 10,
}
r = requests.post(f"{BASE}/create_video_shorts", json=payload, timeout=900)
r.raise_for_status()
data = r.json()
if data.get("success"):
    name = data["video_path"].rsplit("/", 1)[-1]
    with requests.get(f"{BASE}/serve_video/{name}", stream=True, timeout=120) as dl:
        with open("out.mp4", "wb") as f:
            for chunk in dl.iter_content(1 << 16):
                f.write(chunk)
    print("saved out.mp4")
else:
    print("render failed:", data)
```

## CLI

There is no separate CLI binary — the repo ships scripts:

| Command | What it does |
|---|---|
| `make demo` | pulls the prebuilt image, starts the engine, renders `sample_assets/demo_payload.json`, stops the container |
| `make example SLUG=<slug>` | same, with `examples/<slug>/script.json` (see [examples/README.md](../examples/README.md)) |
| `make demo-clips` | render the bundled clip-montage payload |
| `make up` / `make down` / `make logs` / `make health` | container lifecycle |
| `python scripts/generate_example_voices.py` | regenerate example voices (needs network + `edge-tts`) |

## n8n — Google Sheet row → video

Minimal workflow (3 nodes + 1 wait), no extra packages needed:

1. **Google Sheets → Trigger** (or *Google Sheets → Get rows* on a schedule): columns
   `script`, `slug`, `status`.
2. **HTTP Request** — method `POST`, URL `http://shine-engine:5000/create_video_shorts`
   (use your container/host name; same Docker network → container name, otherwise the
   host IP / tunnel URL), *Send JSON*, timeout `900000` ms (the node's Timeout setting).
   Body (expression mode):
   ```json
   {
     "brand": "shine",
     "script": "{{ $json.script }}",
     "voice_path": "/app/shine_data/voice/examples/hero.mp3",
     "background_mode": "procedural",
     "procedural_style": "liquid_gradients",
     "seed": 0,
     "seconds": 15
   }
   ```
   Without `voice_path` the engine runs TTS — set `FISH_API_KEY` or `GEMINI_API_KEY` on
   the engine container for that.
3. **HTTP Request** — `GET http://shine-engine:5000/render_status` (optional dashboard
   progress; `/ui` is a browser page, not JSON).
4. **Google Sheets → Update row**: `status = done`, `video = {{ $json.video_path }}` — or
   download via `GET /serve_video/<basename>` and hand the binary to the next node
   (**HTTP Request** with *Response Format: File* → YouTube / Google Drive node).

Batch behaviour: the engine renders one job at a time (HTTP 429 if busy) — in n8n either
let the node wait (synchronous POST above) or loop with **Wait → GET /render_status**
until `percent_complete` reaches 100.

## Make / Zapier — webhook recipe

Both are the same shape: *trigger → HTTP request → poll → deliver*.

1. **Trigger**: Google Sheets row added / Typeform / form webhook.
2. **HTTP module** (Zapier *Webhooks by Zapier → Custom Request*, Make *HTTP → Make a
   request*):
   - Method: `POST`
   - URL: `https://<your-tunnel>/create_video_shorts` (engine must be reachable — use
     Cloudflare Tunnel / ngrok and set `PUBLIC_BASE_URL`)
   - Headers: `Content-Type: application/json`
   - Body: the JSON payload from step 2 above
   - **Timeout: 15 min** (Zapier min is 30 s default; use "Wait for response" only when
     your plan allows long requests — otherwise split: Make's timeout is 40 s by default
     too, so prefer the async style below).
3. **Async style (recommended for 30 s timeouts):** the engine has no job-queue endpoint
   that accepts an async flag on this route — the simple pattern is to call
   `/create_video_shorts` from a worker (n8n self-hosted, cron + curl) and let the module
   poll `GET /render_status` from a separate scheduled step. For Zapier/Make cloud
   webhooks this means: webhook step only stores the request; a 5-minute *Schedule* step
   calls your small wrapper that does the POST with a long timeout. See
   [`examples/`](../examples/) for ready payloads.

## Postman

- Import [`postman_collection.json`](postman_collection.json) → set `baseUrl` →
  run *Render hero example*.
- Or import [`openapi.yaml`](openapi.yaml) into Postman/Insomnia to generate the same
  requests.

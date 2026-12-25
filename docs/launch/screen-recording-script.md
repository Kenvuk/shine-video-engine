# 30-second screen-recording script

Goal: one take, no narration needed (or light narration), shows JSON → command → MP4 →
render time on screen. 1440×900 or 1920×1080 terminal + file view. Record at ≥ 30 fps;
export MP4 < 5 MB. Keep it to 30 s.

| Time | Shot | On screen | Action / caption |
|---|---|---|---|
| 0:00–0:04 | Terminal (clean, large font, dark) | `examples/hero/script.json` in a side pane | Caption: "a JSON payload…" — highlight `script`, `voice_path`, `procedural_style`, `seconds` |
| 0:04–0:08 | Terminal | `git clone https://github.com/Kenvuk/shine-video-engine && cd shine-video-engine` | Typed or pasted in one go. Caption: "clone" |
| 0:08–0:12 | Terminal | `make example SLUG=hero` | Caption: "one command: pull image → start engine → POST → render" |
| 0:12–0:18 | Terminal | stream of progress lines (`waiting for /health`, JSON showing before, POST…) | Speed up 8× (time-lapse) with a small on-screen clock ticking — do not fake a timestamp |
| 0:18–0:23 | Terminal | `{"success":true, … "video_path":"…/shorts_….mp4"}` and the printed host path | Caption with the real wall time (e.g. "4 min 59 s on this laptop") |
| 0:23–0:28 | File preview | play `examples/hero/output.mp4` (muted, looping 3–4 s of captions + gradient) | Caption: "1080×1920 · 30 fps · H.264 + AAC" |
| 0:28–0:30 | GitHub repo tab | README hero + "MIT · self-hosted · Docker" | Caption: "github.com/Kenvuk/shine-video-engine — MIT" |

Recording tips:
- Use the **engine's own output** (`examples/hero/output.mp4`) for the preview shot — do
  not cut to a different clip.
- Disclose speed-ups: put "8× speed" text on the timelapse segment.
- Don't overlay a synthetic "1.2s render" timer — show the terminal's real timestamps.
- If you don't have Docker on the recording machine, record the bare-metal path instead
  (`SHINE_DATA_DIR=$PWD/sample_assets python k.py` + curl) and caption it "bare-metal run".
- Export: `ffmpeg -i raw.mov -vf scale=1280:-2 -c:v libx264 -crf 26 -preset slow -an
  screen-recording.mp4` (~2–4 MB).

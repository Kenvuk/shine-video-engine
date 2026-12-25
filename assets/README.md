# assets/

All files here are original to this repository and released under the repo licence
(MIT) — they contain no third-party media.

| File | What | How it is made |
|---|---|---|
| `hero.gif` | 9 s looping preview of the hero example | `ffmpeg` from `examples/hero/output.mp4` (see below) |
| `hero-poster.jpg` | still frame for the hero GIF | `ffmpeg -ss 6 -i examples/hero/output.mp4 -frames:v 1` |
| `safe-zone-reference.png` | 9:16 UI safe-zone diagram (TikTok/Reels/Shorts) | `python scripts/make_safe_zone.py` (Pillow, generated) |
| `social-preview.png` | 1280×640 GitHub social preview ("JSON → MP4") | rendered from an HTML template (repo-local, no external fonts) |

Regenerate the hero GIF / poster from any fresh render:

```bash
ffmpeg -y -i examples/hero/output.mp4 -t 9 \
  -vf "fps=11,scale=360:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer" \
  assets/hero.gif
ffmpeg -y -ss 6 -i examples/hero/output.mp4 -frames:v 1 -q:v 2 assets/hero-poster.jpg
```

`social-preview.png` is uploaded manually in GitHub → Settings → General → Social
preview (GitHub has no API for it) — see `docs/repo-metadata.md`.

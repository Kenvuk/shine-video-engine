# Sample asset credits & licenses

Everything in this directory is either **procedurally generated** by this repository
(CC0-1.0 — public domain dedication, no attribution required) or third-party with its
own license noted below. Re-create the generated assets with
`python scripts/make_sample_assets.py`.

## Generated (CC0-1.0)

| File | What it is | Source |
|------|------------|--------|
| `backgrounds/bg_01.jpg` | Purple/blue bokeh gradient | `scripts/make_sample_assets.py` |
| `backgrounds/bg_02.jpg` | Warm amber gradient | `scripts/make_sample_assets.py` |
| `backgrounds/bg_03.jpg` | Teal/mint gradient | `scripts/make_sample_assets.py` |
| `backgrounds/bg_04_dark-gradient.jpg` | Near-black cinematic gradient + stars | `scripts/make_sample_assets.py` |
| `backgrounds/bg_05_warm-neutral.jpg` | Sand/cream neutral backdrop | `scripts/make_sample_assets.py` |
| `backgrounds/bg_06_tech-circuit.jpg` | Dark navy circuit traces | `scripts/make_sample_assets.py` |
| `backgrounds/bg_07_paper-texture.jpg` | Off-white paper fibre texture | `scripts/make_sample_assets.py` |
| `music/ambient.mp3` | Slow synth pad (36 s loop) | `scripts/make_sample_assets.py` |
| `music/upbeat.mp3` | 120 BPM major arpeggio (36 s loop) | `scripts/make_sample_assets.py` |
| `music/chill.mp3` | 80 BPM lo-fi pad + plucks (36 s loop) | `scripts/make_sample_assets.py` |
| `clips/raw/clip_gradient.mp4` | 6 s 1080×1920 flowing gradient | `scripts/make_sample_assets.py` |
| `clips/raw/clip_particles.mp4` | 6 s 1080×1920 drifting particles | `scripts/make_sample_assets.py` |
| `clips/raw/clip_text_card.mp4` | 6 s 1080×1920 colour-block title card | `scripts/make_sample_assets.py` |
| `frames/clip_gradient.jpg` | Still from `clip_gradient.mp4` | `scripts/make_sample_assets.py` |
| `frames/clip_particles.jpg` | Still from `clip_particles.mp4` | `scripts/make_sample_assets.py` |
| `frames/clip_text_card.jpg` | Still from `clip_text_card.mp4` | `scripts/make_sample_assets.py` |

## Example voices (generated, CC0-1.0)

Per-example narration for `examples/<slug>/script.json`, synthesized with Edge-TTS
`en-US-AriaNeural` (same source as the bundled demo voice) by
`scripts/generate_example_voices.py` (needs network):

`voice/examples/hero.mp3`, `motivational-quote.mp3`, `product-promo.mp3`,
`news-recap.mp3`, `reddit-story.mp3`, `faceless-explainer.mp3`,
`real-estate-listing.mp3`, `recipe-card.mp3`, `workout-tip.mp3`, `sale-promo.mp3`,
`language-learning.mp3`, `local-business-ad.mp3`

Regenerate: `python scripts/generate_example_voices.py` (or `... <slug>` for one).

## Voice (generated, CC0-1.0)

| File | What it is | Source |
|------|------------|--------|
| `voice/demo_voice.mp3` | English narration for the demo payloads (12.7 s) | Synthesized with Microsoft Edge TTS (`en-US-AriaNeural`); no personal data, no third-party media |

## Demonstrated-by demo payloads (not third-party content)

| File | What it is |
|------|------------|
| `demo_payload.json` | Default payload — procedural background, bundled voice |
| `demo_payload_clips.json` | Variant payload — uses the bundled clips in `clips/raw/` |

## Third-party fonts (NOT generated — original licenses apply)

These fonts are bundled only so the demo renders look right. If you redistribute the
repository, keep the upstream licenses with them.

| File | Family | License / source |
|------|--------|------------------|
| `fonts/Montez.ttf` | Montez | SIL Open Font License 1.1 — Google Fonts (Nicole Fally) |
| `fonts/Caveat-Bold.ttf` | Caveat Bold | SIL Open Font License 1.1 — Google Fonts (Impallari Type) |
| `fonts/Fraunces.ttf` | Fraunces Bold | SIL Open Font License 1.1 — Google Fonts (Undercase Type) |
| `fonts/Mileast.otf` | Mileast | Upstream font license (bundled for demo use; replace with your own licensed font if unsure) |

## Not covered

Files generated at runtime under `sample_assets/final/` and `sample_assets/cache/` are
outputs of your own renders and are git-ignored — they are not part of the kit.

# Examples gallery

Twelve ready-to-render payloads. Each folder has `script.json` (the request body),
`output.mp4` (rendered by this engine), `README.md` (command, numbers, notes) and
`meta.json` (measured metrics).

> **About the committed outputs.** `output.mp4` here is the engine render **re-encoded
> once** with `ffmpeg` (`libx264`, crf 30, preset slow, `+faststart`) to keep the
> repository small — the engine's default export preset is `ultrafast` crf 28, which
> produced 2.7–19.8 MB per clip (recorded per example as `render_bytes_native` in
> `meta.json`). Visual content is identical; the re-encode is disclosed in every
> example's `README.md` and `meta.json.output_note`. `render_time_sec` is the **engine**
> wall time, not the re-encode. Voices were generated with Edge-TTS (`en-US-AriaNeural`)
> — regenerate them with `python scripts/generate_example_voices.py` (needs network).
> Captions are the fixed brand style (Mileast, cream text, orange sentence-final word);
> the payload has no caption-preset field.

**Render the exact video** (Docker; pulls the prebuilt image, starts the engine, POSTs
`script.json`, prints where the MP4 landed in `sample_assets/final/`):

```bash
make example SLUG=motivational-quote
# aliases: make demo JSON=examples/motivational-quote/script.json
#          make demo PAYLOAD=examples/motivational-quote/script.json
```

| Slug | Description | Command | Background preset | Duration | Render time* | Committed size |
|---|---|---|---|---|---|---|
| [hero](hero/) | README hero — 15 s sample with voice-over, captions and a liquid-gradient plate | `make example SLUG=hero` | `liquid_gradients` | 15.0 s | 300.0 s | 1.2 MB |
| [motivational-quote](motivational-quote/) | Short spoken quote over volumetric fog | `make example SLUG=motivational-quote` | `volumetric_fog` | 10.1 s | 172.4 s | 461 KB |
| [product-promo](product-promo/) | Product launch line over glowing orbs | `make example SLUG=product-promo` | `glowing_orbs` | 10.1 s | 182.0 s | 526 KB |
| [news-recap](news-recap/) | Three-bullet news recap over a digital grid | `make example SLUG=news-recap` | `digital_grids` | 10.1 s | 138.0 s | 649 KB |
| [reddit-story](reddit-story/) | First-person story hook over atmospheric light rays | `make example SLUG=reddit-story` | `atmospheric_light_rays` | 10.1 s | 147.6 s | 482 KB |
| [faceless-explainer](faceless-explainer/) | One-concept explainer over an energy-field plate | `make example SLUG=faceless-explainer` | `energy_fields` | 10.1 s | 135.0 s | 804 KB |
| [real-estate-listing](real-estate-listing/) | Listing highlights over organic flowing shapes | `make example SLUG=real-estate-listing` | `organic_flowing_shapes` | 10.1 s | 132.3 s | 509 KB |
| [recipe-card](recipe-card/) | Quick recipe voice-over over floating particles | `make example SLUG=recipe-card` | `floating_particles` | 10.1 s | 125.5 s | 652 KB |
| [workout-tip](workout-tip/) | Fitness tip over an abstract-waveform plate | `make example SLUG=workout-tip` | `abstract_waveforms` | 10.1 s | 122.6 s | 864 KB |
| [sale-promo](sale-promo/) | Promo-code CTA over neon marbling | `make example SLUG=sale-promo` | `neon_marbling` | 10.1 s | 131.8 s | 1.3 MB |
| [language-learning](language-learning/) | Vocabulary word + pronunciation over geometric structures | `make example SLUG=language-learning` | `geometric_structures` | 10.1 s | 131.0 s | 871 KB |
| [local-business-ad](local-business-ad/) | Neighbourhood bakery line over fluid distortions | `make example SLUG=local-business-ad` | `fluid_distortions` | 10.1 s | 114.0 s | 720 KB |

\* Render times were measured on **x86_64 — Intel Core i5-8265U (8 threads), 15 GB RAM,
ffmpeg 7.1.5, Python 3.14.9, engine commit `4beca53`**, each render run **alone**
(sequentially, uncontended; the earlier two-at-a-time numbers are kept per example as
`render_time_sec_contended` in `meta.json`). `hero` ran alone (300 s HTTP; 265.9 s
direct in benchmarks). Cross-machine numbers and peak memory:
[`benchmarks/README.md`](../benchmarks/README.md).

## Looks without scripts — `examples/presets/`

Five payloads demonstrating distinct visual recipes using only documented fields:
`look-liquid-glass.json`, `look-neon-marble.json`, `look-volumetric-fog.json`,
`look-orb-glow.json`, `look-clip-montage.json`. They reuse the bundled demo voice and
are documented in [`docs/presets.md`](../docs/presets.md).

```bash
make demo JSON=examples/presets/look-neon-marble.json
```

## Adding your own

Copy any folder as a template, keep the four files (`script.json`, `output.mp4` ≤ 2 MB,
`README.md`, `meta.json`), and open a PR — rules are in
[CONTRIBUTING.md](../CONTRIBUTING.md#adding-an-example).

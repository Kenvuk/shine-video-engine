# Comparison — SHINE vs. alternatives

Factual, link-backed comparison. Vendor pricing and features change often; **links were
last checked 2026-12-25** (some vendor pages were unreachable from the authoring
environment — marked "unverified fetch"). Corrections via issue/PR welcome.

| | **SHINE Video Engine** | [Remotion](https://www.remotion.dev/docs/) | [JSON2Video](https://json2video.com/) | [Creatomate](https://creatomate.com/) | [Shotstack](https://shotstack.io/) | Manual editing (Premiere / CapCut / DaVinci) |
|---|---|---|---|---|---|---|
| Self-hosted? | **Yes** — Docker image, runs on your VPS/Pi | Yes (renders in Node; optional cloud render) | No — SaaS API | No — SaaS API | No — SaaS API | Local app / desktop |
| License | **MIT** | [Remotion License](https://www.remotion.dev/license) (free for individuals & small teams, paid company licence) | Proprietary SaaS | Proprietary SaaS | Proprietary SaaS | Proprietary app |
| Pricing model | Free + your hardware | Free licence tier; optional paid [cloud rendering](https://www.remotion.dev/docs/) | Credit/plan based ([pricing](https://json2video.com/pricing/) — unverified fetch) | Subscription tiers ([pricing](https://creatomate.com/pricing) — unverified fetch) | Credit tiers ([pricing](https://shotstack.io/pricing)) | One-off / subscription per editor |
| Min hardware | 2 vCPU, ~2 GB free RAM (ARM64 tested) | Any Node host + Chrome headless (more RAM for 1080p) | None (SaaS) | None (SaaS) | None (SaaS) | A capable desktop |
| API shape | REST JSON: `POST /create_video_shorts` etc. | React components → `npx remotion render` (JS) | REST JSON templates | REST JSON + templates | REST JSON timelines | GUI |
| Caption support | Built-in word-timed captions (Whisper timings), fixed brand style | Via `@remotion/captions` + your code | Templates with subtitle elements | Template elements | `subtitles` clip type | Built-in / add-ons |
| TTS support | Optional: Kokoro (local), Fish Audio API, Gemini TTS + bring your own audio | Bring your own (any audio asset) | Integrations/providers | Integrations/providers | Bring your own | Bring your own |
| Vertical 9:16 | Yes — native render target | Yes — any composition size | Yes — templates | Yes — templates | Yes — any resolution | Yes |
| Lock-in | None (MIT, your files) | Low-medium (React/Node codebase) | High (SaaS templates) | High (SaaS templates) | Medium (JSON timelines, exportable media) | Medium (project files) |
| Best for | Self-hosters automating captioned 9:16 shorts / 16:9 long-form from a JSON payload; n8n/cron pipelines | Teams that want full design control in code (React) with bespoke motion graphics | No-code SaaS automation with ready templates | No-code template-driven video at scale | API-driven video at scale with timeline JSON | One-off polished edits |

Notes:

- **SHINE is narrow on purpose** — a JSON payload in, a captioned vertical MP4 out. It is
  not a motion-design toolkit like Remotion, and it has no hosted SaaS.
- **Renders are CPU-bound and serialized** (one job at a time per instance): 214–287 s
  for a 15 s 1080×1920 clip on a 2-vCPU ARM64 VPS; 3 m 58 s on an x86_64 laptop.
  Numbers and commands: [`benchmarks/README.md`](../benchmarks/README.md).
- SaaS vendors above list their own current prices/quotas on the linked pricing pages —
  we don't copy them here because they change.

## Break-even

Simple model, only for order-of-magnitude thinking:

```
break-even videos  =  setup_cost  ÷  (saas_price_per_video − marginal_cost_per_video)

setup_cost            = one-off money + your time × your hourly rate
saas_price_per_video  = vendor's effective price for one comparable rendered video
marginal_cost_per_video = electricity + any API calls you add (SHINE itself: ~£0)
```

Worked examples — **assumed inputs, clearly labelled** (assume VPS $5/month already paid
for other work → incremental host cost $0; 15 s 1080×1920 render takes ~5 min CPU; a
4-core VPS can do roughly ~250 renders/month at that rate):

| Assumption set | setup_cost | saas_price / video | marginal / video | break-even |
|---|---|---|---|---|
| A. Hobbyist, 2 h setup at $0, SaaS $0.50/video | $0 | $0.50 | ~$0 | **0 videos** (SHINE wins on cash immediately; you pay in time) |
| B. Paid time: 6 h setup at $30/h, SaaS $0.50/video | $180 | $0.50 | ~$0 | **~360 videos** (≈1.5 months at 8/day) |
| C. Paid time: 6 h at $30/h, SaaS $0.10/video | $180 | $0.10 | ~$0 | **~1,800 videos** (at 8/day ≈ 7.5 months) |

SaaS prices above are **assumed placeholders** to show the shape of the maths; put in
your own vendor quote. The lesson: if your time is cheap or you already run a box,
SHINE pays back immediately; if you bill your setup time at a high rate and your volume
is small, a SaaS can be cheaper — decide with your own numbers.

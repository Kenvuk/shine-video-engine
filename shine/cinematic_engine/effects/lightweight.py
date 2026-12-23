"""
SHINE Lightweight Effect Library
================================

62 CPU-friendly, deterministic visual effects for the SHINE cinematic engine,
plus the 16 four-effect packs built from them.

HARD CONSTRAINT
---------------
Every effect here is implemented with NumPy / OpenCV / Pillow operations only.
No ML models, no segmentation, no optical flow, no depth, no GPU.

Excluded by design (too expensive for a 2 vCPU / 11 GB box):
Paper Shatter, Liquid Screen, Emulsion Melt, Brushstroke, Mixed Media,
Watercolor Bleed, Shattered Mirror, Block Shatter, Face Stack, and anything
else requiring segmentation, particle simulation or multi-pass optical flow.

INTEGRATION
-----------
`clip_composition._apply_single_effect()` keeps its existing branches and
delegates any *unknown* effect name to `apply_lightweight_effect()` below.
Nothing existing is modified or duplicated: the three effects that already
exist in the live compositor (chromatic aberration, grain, light leak) are
marked ``reused=True`` and are NOT re-implemented.

Frames are float32 (H, W, 3) in 0..255 RGB, the same contract the existing
effect branches use.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

try:
    import cv2
    HAS_CV2 = True
except ImportError:  # pragma: no cover
    HAS_CV2 = False

try:
    from PIL import Image, ImageDraw
    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False


# ═══════════════════════════════════════════════════════════════════════════
# REGISTRY TYPES
# ═══════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class EffectSpec:
    """One entry of the authoritative effect registry."""
    name: str                              # human name, e.g. "CRT Monitor"
    implementation: str                    # function name, e.g. "effect_crt_monitor"
    category_tags: Tuple[str, ...]
    estimated_server_cost: str             # "low" | "low-medium" | "medium"
    libraries: Tuple[str, ...]
    compatibility_tags: Tuple[str, ...]
    reused: bool = False                   # True -> lives in the live compositor already


# ═══════════════════════════════════════════════════════════════════════════
# SMALL NUMERIC HELPERS  (all vectorised, no python loops over pixels)
# ═══════════════════════════════════════════════════════════════════════════

def _u8(a: np.ndarray) -> np.ndarray:
    return np.clip(a, 0, 255).astype(np.uint8)


def _lum(a: np.ndarray) -> np.ndarray:
    """Rec.601 luma, returns (H, W) float32."""
    return a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114


def _rs(rng: Any) -> np.random.RandomState:
    """Deterministic NumPy RNG derived from the caller's random.Random."""
    return np.random.RandomState(rng.randint(0, 2 ** 31 - 1))


def _gblur(a: np.ndarray, k: int) -> np.ndarray:
    if not HAS_CV2:
        return a
    k = max(3, int(k) | 1)
    out = cv2.GaussianBlur(a, (k, k), 0)
    # OpenCV strips a trailing singleton dimension (H,W,1) -> (H,W);
    # restore it so broadcast arithmetic downstream stays valid.
    if out.ndim != a.ndim:
        out = out[..., None]
    return out


def _vig(h: int, w: int, strength: float = 0.35, power: float = 2.0) -> np.ndarray:
    y = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    x = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r = np.sqrt(x * x + y * y) / math.sqrt(2.0)
    return (1.0 - strength * (r ** power))[..., None]


def _scan_mask(h: int, w: int, strength: float = 0.18, period: int = 3,
               offset: int = 0) -> np.ndarray:
    yy = (np.arange(h) + offset) % period
    m = np.where(yy < 1, 1.0 - strength, 1.0).astype(np.float32)
    return m[:, None, None]


def _shift_channel(a: np.ndarray, ch: int, dx: int, dy: int) -> np.ndarray:
    """Integer pixel shift of one channel (chromatic offset)."""
    if not HAS_CV2 or (dx == 0 and dy == 0):
        return a
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    out = a.copy()
    for c in ([ch] if isinstance(ch, int) else list(ch)):
        out[..., c] = cv2.warpAffine(a[..., c], m, (a.shape[1], a.shape[0]),
                                     flags=cv2.INTER_LINEAR,
                                     borderMode=cv2.BORDER_REPLICATE)
    return out


def _sepia(a: np.ndarray, amount: float = 1.0) -> np.ndarray:
    m = np.array([[0.393, 0.769, 0.189],
                  [0.349, 0.686, 0.168],
                  [0.272, 0.534, 0.131]], dtype=np.float32)
    return a * (1.0 - amount) + (a @ m.T) * amount


_BLOCK_CACHE: Dict[Tuple[str, int, int], np.ndarray] = {}


def _block_pattern(kind: str, h: int, w: int, block: int = 8) -> np.ndarray:
    """Cached low-res pattern upscaled with NEAREST (cheap, deterministic)."""
    key = (kind, h, w, block)     # block size must be part of the key
    if key in _BLOCK_CACHE:
        return _BLOCK_CACHE[key]
    rh, rw = max(1, h // block), max(1, w // block)
    g = np.indices((rh, rw))
    if kind == "checker":
        p = ((g[0] + g[1]) % 2).astype(np.float32)
    elif kind == "dots":
        p = (((g[0] % 3) == 0) & ((g[1] % 3) == 0)).astype(np.float32)
    elif kind == "glyph":
        p = (np.sin(g[0] * 12.9898 + g[1] * 78.233) * 43758.5453 % 1.0).astype(np.float32)
        p = (p > 0.62).astype(np.float32)
    elif kind == "hatch":
        p = (((g[0] + g[1]) % 6) < 2).astype(np.float32)
    else:
        p = np.zeros((rh, rw), np.float32)
    up = cv2.resize(p, (w, h), interpolation=cv2.INTER_NEAREST) if HAS_CV2 else p
    _BLOCK_CACHE[key] = up
    return up


def _add_noise(a: np.ndarray, rng: Any, amount: float, mono: bool = False) -> np.ndarray:
    h, w = a.shape[:2]
    r = _rs(rng)
    if mono:
        n = r.randn(h, w).astype(np.float32)[..., None]
    else:
        n = r.randn(h, w, 3).astype(np.float32)
    return a + n * amount


# ═══════════════════════════════════════════════════════════════════════════
# RETRO / SIGNAL  (19 new)
# ═══════════════════════════════════════════════════════════════════════════

def effect_crt_monitor(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Scanlines + phosphor RGB mask + barrel vignette + soft glow."""
    h, w = frame.shape[:2]
    out = _gblur(frame, 3) * 0.25 + frame * 0.75
    mask = np.ones((h, w, 3), np.float32)
    x = np.arange(w) % 3
    mask[..., 0] *= np.where(x == 0, 1.06, 0.94)
    mask[..., 1] *= np.where(x == 1, 1.06, 0.94)
    mask[..., 2] *= np.where(x == 2, 1.06, 0.94)
    out = out * mask * _scan_mask(h, w, 0.16, 3) * _vig(h, w, 0.30)
    return out


def effect_vhs_tape(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """VHS: chroma bleed, jitter band, luma noise."""
    h, w = frame.shape[:2]
    out = _shift_channel(frame, 0, 3, 0)
    out = _shift_channel(out, 2, -3, 0)
    r = _rs(rng)
    y0 = r.randint(0, max(1, h - h // 8))
    band = out[y0:y0 + h // 8]
    if band.size:
        out[y0:y0 + h // 8] = np.roll(band, r.randint(-14, 14), axis=1)
    out = _add_noise(out, rng, 6.0)
    out = out * 0.94 + _gblur(out, 5) * 0.06
    return out * _scan_mask(h, w, 0.10, 4)


def effect_ntsc_broadcast(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """NTSC: chroma downsampling bleed + dot crawl stripes."""
    h, w = frame.shape[:2]
    if HAS_CV2:
        small = cv2.resize(frame, (max(1, w // 3), h), interpolation=cv2.INTER_AREA)
        up = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    else:
        up = frame
    y = _lum(frame)[..., None]
    out = y * 0.72 + up * 0.28
    crawl = (((np.arange(w) * 0.6 + frame_n * 0.9) % 2) < 1).astype(np.float32)
    out = out * (1.0 - (1.0 - crawl)[None, :, None] * 0.05)
    return _add_noise(out, rng, 4.0)


def effect_one_bit_dither(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Ordered 4x4 Bayer dither to 1 bit per channel."""
    bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6],
                      [3, 11, 1, 9], [15, 7, 13, 5]], dtype=np.float32) / 16.0
    h, w = frame.shape[:2]
    thr = np.tile(bayer, (h // 4 + 1, w // 4 + 1))[:h, :w][..., None] * 255.0
    lum = _lum(frame)[..., None]
    return np.where(lum > thr, 255.0, 0.0) * np.array([1.0, 1.0, 1.0], np.float32)


def effect_posterize(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    levels = 5.0
    return np.round(frame / 255.0 * (levels - 1)) / (levels - 1) * 255.0


def effect_green_terminal(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """P1 phosphor green, monochrome + scanlines."""
    h, w = frame.shape[:2]
    y = _lum(frame)[..., None]
    out = y * np.array([0.18, 1.0, 0.32], np.float32)
    out = out * _scan_mask(h, w, 0.22, 3, frame_n % 3)
    return out + _gblur(out, 7) * 0.12


def effect_digital_glitch(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Block displacement + RGB split burst."""
    h, w = frame.shape[:2]
    out = _shift_channel(frame, 0, 6, 0)
    out = _shift_channel(out, 2, -6, 0)
    r = _rs(rng)
    if r.random() < 0.65:
        for _ in range(2):
            bh = r.randint(8, max(9, h // 10))
            y0 = r.randint(0, max(1, h - bh))
            out[y0:y0 + bh] = np.roll(out[y0:y0 + bh], r.randint(-40, 40), axis=1)
    return out


def effect_analog_glitch(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Rolling band displacement + chroma bleed (tape-like)."""
    h, w = frame.shape[:2]
    out = _shift_channel(frame, 2, -4, 0)
    r = _rs(rng)
    y0 = int((frame_n * 7) % max(1, h - h // 6))
    band = out[y0:y0 + h // 6]
    if band.size:
        out[y0:y0 + h // 6] = np.roll(band, r.randint(-10, 10), axis=1) * 1.04
    return out


def effect_webcam_95(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Low-res webcam: chunky pixels, mild desat, noise."""
    h, w = frame.shape[:2]
    if HAS_CV2:
        small = cv2.resize(frame, (max(1, w // 5), max(1, h // 5)),
                           interpolation=cv2.INTER_AREA)
        out = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    else:
        out = frame
    g = _lum(out)[..., None]
    out = out * 0.72 + g * 0.28
    return _add_noise(out, rng, 7.0)


def effect_code_rain(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Green matrix-style glyph columns over a dark grade."""
    h, w = frame.shape[:2]
    out = frame * 0.34
    pat = _block_pattern("glyph", h, w, block=6)
    rr = _rs(rng)
    col = (rr.rand(w) > 0.86).astype(np.float32)
    col = cv2.GaussianBlur(col[None, :], (1, 21), 0)[0] if HAS_CV2 else col
    rain = pat * col[None, :]
    glow = np.array([0.12, 1.0, 0.30], np.float32)
    return out + rain[..., None] * glow * 120.0


def effect_crt_power_off(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Collapse to a bright horizontal line then a dot."""
    h, w = frame.shape[:2]
    ph = 0.05 + 0.95 * ((frame_n % 30) / 30.0)
    if ph < 0.55:
        out = frame * (1.0 - ph)
    else:
        out = frame * 0.06
        band = int(h * 0.5)
        k = int(10 + 60 * (1.0 - ph))
        out[band - k:band + k] = np.minimum(255.0, out[band - k:band + k] + 180.0)
    return out


def effect_scan_smear(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Horizontal smear of the brightest rows."""
    h, w = frame.shape[:2]
    lum = _lum(frame)
    rowmax = lum.max(axis=1, keepdims=True)
    weight = np.clip((rowmax - 150.0) / 105.0, 0, 1)[:, None]
    if HAS_CV2:
        sm = cv2.blur(frame, (41, 1))
    else:
        sm = frame
    return frame * (1 - 0.6 * weight) + sm * (0.6 * weight)


def effect_signal_loss(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Dropout blocks + static."""
    h, w = frame.shape[:2]
    out = frame.copy()
    r = _rs(rng)
    for _ in range(3):
        bh, bw = r.randint(6, 40), r.randint(40, 260)
        y0, x0 = r.randint(0, max(1, h - bh)), r.randint(0, max(1, w - bw))
        block = r.randn(bh, bw, 3).astype(np.float32) * 70.0 + 90.0
        out[y0:y0 + bh, x0:x0 + bw] = block
    return out


def effect_thermal_noise(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Thermal-camera palette driven by luma."""
    lv = np.clip(_lum(frame) / 255.0, 0, 1)
    stops = np.array([[8, 12, 60], [30, 60, 170], [180, 40, 120],
                      [245, 130, 40], [255, 240, 190]], np.float32)
    pos = np.linspace(0, 1, len(stops), dtype=np.float32)
    # 256-entry LUT + fancy index instead of np.interp over 2.07M px x3
    lut = np.stack([np.interp(np.linspace(0, 1, 256), pos, stops[:, c])
                    for c in range(3)], -1).astype(np.float32)
    out = lut[np.clip((lv * 255.0).astype(np.uint8), 0, 255)]
    return out + _add_noise(out, rng, 5.0)


def effect_phosphor_ghost(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Lagging phosphor trail (offset blurred copy)."""
    h, w = frame.shape[:2]
    ghost = _gblur(np.roll(frame, 5, axis=1), 9)
    out = np.maximum(frame, ghost * 0.35)
    return out * _scan_mask(h, w, 0.10, 3)


def effect_raster_lines(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    return frame * _scan_mask(h, w, 0.34, 2)


def effect_teletext_pattern(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Blocky teletext: 8px cells, reduced palette."""
    h, w = frame.shape[:2]
    if HAS_CV2:
        small = cv2.resize(frame, (max(1, w // 8), max(1, h // 8)),
                           interpolation=cv2.INTER_AREA)
        out = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    else:
        out = frame
    pal = np.round(out / 64.0) * 64.0
    return pal * 0.8 + out * 0.2


def effect_ascii_mosaic(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """ASCII-art cell mosaic: luminance quantised into glyph-like cells."""
    h, w = frame.shape[:2]
    if HAS_CV2:
        small = cv2.resize(frame, (max(1, w // 10), max(1, h // 10)),
                           interpolation=cv2.INTER_AREA)
        cells = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    else:
        cells = frame
    lv = np.round(_lum(cells) / 255.0 * 6.0) / 6.0
    return np.repeat(lv[..., None], 3, axis=2) * 255.0 * 0.9 + cells * 0.1


def effect_glyph_grid(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Grid of small glyph marks weighted by luminance."""
    h, w = frame.shape[:2]
    grid = _block_pattern("glyph", h, w, block=9)
    y = _lum(frame)[..., None] / 255.0
    return frame * 0.55 + grid[..., None] * y * 200.0


# ═══════════════════════════════════════════════════════════════════════════
# FILM / PHOTOGRAPHY  (9 new)
# ═══════════════════════════════════════════════════════════════════════════

def effect_vintage_film(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = _sepia(frame, 0.42)
    out = _add_noise(out, rng, 5.0, mono=True)
    return out * _vig(h, w, 0.34)


def effect_overexposed_film(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = frame * 1.18 + 22.0
    hi = np.clip((_lum(out) - 175.0) / 80.0, 0, 1)[..., None]
    out = out + _gblur(out, 25) * hi * 0.55
    return out


def effect_film_burn(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    edge = 1.0 - _vig(h, w, 1.0, 1.4)
    n = _block_pattern("glyph", h, w, block=14)
    burn = np.clip(edge[..., 0] * 1.3 + n * 0.5, 0, 1)[..., None]
    col = np.array([255.0, 120.0, 30.0], np.float32)
    return frame * (1 - 0.55 * burn) + burn * col


def effect_instant_photo(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = frame * 0.92 + 14.0
    out = out * np.array([1.05, 1.0, 0.95], np.float32)
    return out * _vig(h, w, 0.26)


def effect_super_8(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = frame * np.array([1.08, 0.98, 0.86], np.float32)
    out = np.roll(out, (frame_n % 3) - 1, axis=1)
    out = _add_noise(out, rng, 9.0, mono=True)
    return out * _vig(h, w, 0.40)


def effect_cross_process(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """C-41 in E-6: cyan shadows, yellow highlights, punchy."""
    a = frame / 255.0
    r = np.clip(a[..., 0] ** 0.88, 0, 1)
    g = np.clip(a[..., 1] ** 1.02, 0, 1)
    b = np.clip(a[..., 2] ** 1.22, 0, 1)
    return np.stack([r, g, b], -1) * 255.0


def effect_sepia_tintype(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = _sepia(frame, 0.85)
    out = out * 0.86 + _gblur(out, 3) * 0.14
    out = _add_noise(out, rng, 7.0, mono=True)
    return out * _vig(h, w, 0.45)


def effect_lumen_print(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """High-key warm monochrome soft glow."""
    h, w = frame.shape[:2]
    y = _lum(frame)[..., None]
    base = 255.0 - y * 0.72
    warm = np.array([1.06, 1.0, 0.9], np.float32)
    return base * warm + _gblur(base, 31) * 0.25


def effect_light_painting(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Long-exposure streaks from highlights."""
    h, w = frame.shape[:2]
    hi = np.clip((_lum(frame) - 150.0) / 105.0, 0, 1)[..., None]
    streaks = _gblur(_shift_channel(frame, 0, 40, 0), 33)
    return frame + streaks * hi * 0.9


# ═══════════════════════════════════════════════════════════════════════════
# COLOR / LIGHT  (7 new)
# ═══════════════════════════════════════════════════════════════════════════

def effect_glam_bloom(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    hi = np.clip((_lum(frame) - 150.0) / 105.0, 0, 1)[..., None]
    return frame + _gblur(frame, 41) * hi * 0.85


def effect_chroma_burn(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    mx = frame.max(axis=2, keepdims=True)
    mn = frame.min(axis=2, keepdims=True)
    sat = np.clip((mx - mn) / 128.0, 0, 1)
    hot = frame * sat
    return frame + _gblur(hot, 37) * 0.5


def effect_frosted_glass(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    out = _gblur(frame, 9)
    out = _add_noise(out, rng, 3.5)
    return out * 1.03 + 8.0


def effect_blue_hour_fog(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    out = frame * 0.86 + 26.0
    out = out * np.array([0.80, 0.92, 1.18], np.float32)
    return out + _gblur(out, 45) * 0.14


def effect_pastel_mask(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    g = _lum(frame)[..., None]
    out = frame * 0.42 + g * 0.58
    out = out * 0.86 + 40.0
    return out * np.array([1.02, 0.98, 1.05], np.float32)


def effect_solarized_streak(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    out = np.where(_lum(frame)[..., None] > 168.0, 255.0 - frame, frame)
    return out + _gblur(_shift_channel(out, 2, 18, 0), 21) * 0.30


def effect_chroma_smear(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    if not HAS_CV2:
        return frame
    out = frame.copy()
    for c, k in ((0, 25), (2, 25)):
        out[..., c] = cv2.blur(frame[..., c], (k, 1))
    return out


# ═══════════════════════════════════════════════════════════════════════════
# PRINT / GRAPHIC  (16 new)
# ═══════════════════════════════════════════════════════════════════════════

def _halftone(frame, cell: int = 6, levels: int = 4, mix: float = 0.65) -> np.ndarray:
    h, w = frame.shape[:2]
    if not HAS_CV2:
        return frame
    y = _lum(frame)
    inv = 1.0 - (np.round(y / 255.0 * (levels - 1)) / (levels - 1))
    # The dot pattern repeats every `cell` px, so build ONE tile and repeat
    # it. Identical output to a full-frame index grid, far cheaper.
    yy, xx = np.mgrid[0:cell, 0:cell].astype(np.float32)
    tile = np.sqrt((xx - cell / 2.0) ** 2 + (yy - cell / 2.0) ** 2)
    dots = np.tile(tile, (h // cell + 1, w // cell + 1))[:h, :w]
    radius = inv * (cell * 0.62)
    dots_bin = np.where(dots <= radius, 0.0, 255.0)[..., None]
    # Keep image detail under the dot screen (was a pure 0/255 replacement)
    return np.asarray(frame, np.float32) * (1.0 - mix) + dots_bin * mix


def effect_pop_art_halftone(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    ht = _halftone(frame, 6, 4)
    out = ht * 0.8 + frame * 0.2
    g = _lum(out)[..., None]
    out = g + (out - g) * 1.85
    return out


def effect_pulp_comic(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    out = np.round(frame / 255.0 * 4) / 4 * 255.0
    y = _lum(out)
    if HAS_CV2:
        e = cv2.Laplacian(y, cv2.CV_32F, ksize=3)
        ink = np.clip(np.abs(e) * 2.2, 0, 255)[..., None]
    else:
        ink = 0.0
    paper = np.array([1.04, 1.0, 0.92], np.float32)
    return out * paper - ink


def effect_70s_magazine(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    out = frame * 0.9 + 18.0
    out = out * np.array([1.10, 1.0, 0.86], np.float32)
    out = out * 0.82 + _halftone(frame, 8, 3) * 0.18
    return _add_noise(out, rng, 3.0, mono=True)


def effect_risograph(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """2-colour duotone with slight misregistration."""
    y = _lum(frame)[..., None] / 255.0
    ink1 = np.array([40.0, 70.0, 160.0], np.float32)
    ink2 = np.array([250.0, 110.0, 90.0], np.float32)
    out = ink1 + (ink2 - ink1) * y
    out = _shift_channel(out, 2, -(frame_n % 3), 0)
    return out


def effect_stipple_duotone(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    y = _lum(frame)[..., None] / 255.0
    pat = _block_pattern("glyph", h, w, block=5)[..., None]
    mask = (pat < (1.0 - y)).astype(np.float32)
    dark = np.array([30.0, 45.0, 70.0], np.float32)
    light = np.array([235.0, 225.0, 205.0], np.float32)
    return light * (1 - mask) + dark * mask


def effect_line_hatch(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    y = _lum(frame)[..., None] / 255.0
    hatch = _block_pattern("hatch", h, w, block=4)[..., None]
    return frame * (0.45 + 0.55 * (1 - hatch * (1 - y)))


def effect_marker_lines(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    y = _lum(frame)
    if HAS_CV2:
        e = cv2.Laplacian(y, cv2.CV_32F, ksize=3)
        strong = np.clip((np.abs(e) - 40.0) / 60.0, 0, 1)[..., None]
    else:
        strong = 0.0
    return frame - strong * 150.0


def effect_hazard_cutout(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = np.round(_lum(frame)[..., None] / 255.0 * 2) / 2 * 255.0
    out = np.repeat(out, 3, axis=2) if out.shape[2] == 1 else out
    band = int(h * 0.06)
    stripe = (((np.indices((band, w))[1] + np.indices((band, w))[0]) % 24) < 12
              ).astype(np.float32)
    col = np.array([250.0, 200.0, 20.0], np.float32)
    out[:band] = out[:band] * stripe[..., None] + col * (1 - stripe[..., None])
    out[-band:] = out[-band:] * stripe[..., None] + col * (1 - stripe[..., None])
    return out


def effect_paint_cutout(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    out = np.round(frame / 255.0 * 6) / 6 * 255.0
    return _gblur(out, 3) * 0.35 + out * 0.65


def effect_geo_collage(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    r = _rs(rng)
    out = frame.copy()
    for _ in range(3):
        y0, x0 = r.randint(0, h - h // 4), r.randint(0, w - w // 4)
        bh, bw = r.randint(h // 8, h // 3), r.randint(w // 8, w // 3)
        patch = out[y0:y0 + bh, x0:x0 + bw]
        out[y0:y0 + bh, x0:x0 + bw] = patch[:, ::-1] * 1.05
    return out


def effect_marker_scribble(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    scrib = _block_pattern("hatch", h, w, block=6)
    y = _lum(frame)[..., None] / 255.0
    return frame * (1 - 0.35 * scrib[..., None] * y)


def effect_xerox_collage(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    y = _lum(frame)
    # Photocopy tone: crush to 2 tones but KEEP the source tonal detail
    # (was np.where(y>132,245,18) = pure black/white, footage invisible).
    tone = np.where(y > 132.0, 245.0, 18.0)
    base = (y * 0.55 + tone * 0.45)[..., None]
    out = np.repeat(base, 3, axis=2)
    out = out + _add_noise(np.zeros((*y.shape, 3), np.float32), rng, 14.0)
    return out


def effect_halftone_fragments(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    ht = _halftone(frame, 5, 3, mix=0.72)
    # irregular fragments (was a strict 'checker' -> looked like a checkerboard
    # pattern no matter what the footage was)
    frag = _block_pattern("glyph", h, w, block=26)[..., None]
    # Halftone as a light dot-screen TEXTURE only: with a max blend of 0.25 the
    # halftone contributes at most ~18%, so footage stays readable (it used to
    # replace half the frame -> source correlation collapsed to 0.18).
    a = 0.25 * (1.0 - frag)
    return frame * (1.0 - a) + ht * a


def effect_dot_screen_cut(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    dots = _block_pattern("dots", h, w, block=4)[..., None]
    y = _lum(frame)[..., None] / 255.0
    return frame * (0.35 + 0.65 * (1 - dots * (1 - y)))


def effect_ink_scribble_fade(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    scr = _block_pattern("hatch", h, w, block=5)[..., None]
    amt = 0.30 * (0.5 + 0.5 * math.sin(frame_n * 0.18))
    return frame * (1 - amt * scr) - amt * 90.0 * scr


def effect_crumpled_print(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    n = _block_pattern("glyph", h, w, block=11)
    shade = _gblur(n[..., None].repeat(3, 2), 17)
    return frame * (1.0 - 0.35 * (1.0 - shade)) + 12.0


# ═══════════════════════════════════════════════════════════════════════════
# DISTORTION / DIGITAL  (8 new)
# ═══════════════════════════════════════════════════════════════════════════

def effect_strip_warp(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = frame.copy()
    strip = max(4, h // 40)
    r = _rs(rng)
    for y0 in range(0, h, strip):
        out[y0:y0 + strip] = np.roll(out[y0:y0 + strip], r.randint(-18, 18), axis=1)
    return out


def effect_double_exposure(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    a = frame
    b = np.roll(frame[:, ::-1], 12, axis=1)
    return a * 0.58 + b * 0.42


def effect_dispersion(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Radial RGB dispersion (spectrum split)."""
    h, w = frame.shape[:2]
    out = _shift_channel(frame, 0, 0, -5)
    out = _shift_channel(out, 2, 0, 5)
    return out


def effect_photo_weave(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    out = frame.copy()
    band = max(2, w // 90)
    for x0 in range(0, w, band):
        off = 0 if (x0 // band) % 2 == 0 else max(1, h // 60)
        out[:, x0:x0 + band] = np.roll(frame[:, x0:x0 + band], off, axis=0)
    return out


def effect_pixel_drag(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    y = _lum(frame)[..., None] / 255.0
    drag = _gblur(_shift_channel(frame, (0, 2), 22, 0), 9)
    return frame * (1 - 0.5 * y) + drag * (0.5 * y)


def effect_floppy_mosaic(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    if not HAS_CV2:
        return frame
    small = cv2.resize(frame, (max(1, w // 12), max(1, h // 12)),
                       interpolation=cv2.INTER_AREA)
    out = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    return np.round(out / 51.0) * 51.0


def effect_y2k_collage(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    h, w = frame.shape[:2]
    r = _rs(rng)
    out = frame.copy()
    cols = 5
    cw = w // cols
    for i in range(cols):
        x0 = i * cw
        off = r.randint(-14, 14)
        out[:, x0:x0 + cw] = np.roll(frame[:, x0:x0 + cw], off, axis=0)
    out = _shift_channel(out, 0, 4, 0)
    return _shift_channel(out, 2, -4, 0)


def effect_maze_contour(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    y = _lum(frame)
    if not HAS_CV2:
        return frame
    e = np.abs(cv2.Laplacian(y, cv2.CV_32F, ksize=3))
    lines = np.clip((e - 18.0) * 2.4, 0, 255)[..., None]
    return frame * 0.35 + lines



# ═══════════════════════════════════════════════════════════════════════════
# PRODUCTION-PACK GRADE EFFECTS (referenced by dream/emotional/minimal)
# ═══════════════════════════════════════════════════════════════════════════

def effect_muted_grade(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Desaturated, softened, slightly cooled film grade."""
    g = _lum(frame)[..., None]
    out = frame * 0.45 + g * 0.55            # pull saturation back
    out = out * np.array([0.98, 0.99, 1.04], np.float32)
    out = out * 0.92 + 12.0                  # lift blacks a touch
    return out * 0.65 + _gblur(out, 3) * 0.35


def effect_subtle_grade(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Gentle contrast + warm lift, the 'quiet premium' look."""
    out = frame * 1.06 + 8.0
    out = out * np.array([1.02, 1.0, 0.97], np.float32)
    return _gblur(out, 3) * 0.20 + out * 0.80


def effect_slow_zoom(frame, t=0.0, frame_n=0, rng=None, cfg=None):
    """Gentle continuous push-in (stands in for the slow_zoom camera move)."""
    if not HAS_CV2:
        return frame
    h, w = frame.shape[:2]
    p = (frame_n % 150) / 150.0
    s = 1.0 + 0.06 * p
    cw, ch = int(w / s), int(h / s)
    x0, y0 = (w - cw) // 2, (h - ch) // 2
    crop = frame[y0:y0 + ch, x0:x0 + cw]
    return cv2.resize(crop, (w, h), interpolation=cv2.INTER_LINEAR)


# ═══════════════════════════════════════════════════════════════════════════
# AUTHORITATIVE REGISTRY
# ═══════════════════════════════════════════════════════════════════════════

EFFECT_SPECS: Dict[str, EffectSpec] = {}


def _reg(name, impl, cats, cost, libs, compat, reused=False):
    EFFECT_SPECS[name] = EffectSpec(name=name, implementation=impl,
                                    category_tags=tuple(cats),
                                    estimated_server_cost=cost,
                                    libraries=tuple(libs),
                                    compatibility_tags=tuple(compat),
                                    reused=reused)


# ── Retro / Signal ────────────────────────────────────────────────────────
_reg("CRT Monitor", "effect_crt_monitor", ("retro", "signal", "crt"), "low",
     ("numpy",), ("retro", "signal", "crt", "analog"))
_reg("VHS Tape", "effect_vhs_tape", ("retro", "signal", "analog"), "low",
     ("numpy", "opencv"), ("retro", "analog", "signal", "glitch"))
_reg("NTSC Broadcast", "effect_ntsc_broadcast", ("retro", "signal"), "low",
     ("numpy", "opencv"), ("retro", "signal", "analog", "broadcast"))
_reg("1-Bit Dither", "effect_one_bit_dither", ("retro", "signal", "print"), "low",
     ("numpy",), ("retro", "print", "mono", "dither"))
_reg("Posterize", "effect_posterize", ("print", "graphic"), "low",
     ("numpy",), ("print", "graphic", "poster", "comic"))
_reg("Green Terminal", "effect_green_terminal", ("retro", "crt", "mono"), "low",
     ("numpy",), ("retro", "crt", "mono", "terminal"))
_reg("Chromatic Aberration", "chromatic_aberration", ("retro", "digital", "glitch"), "low",
     ("numpy",), ("retro", "digital", "glitch", "signal"), reused=True)
_reg("Digital Glitch", "effect_digital_glitch", ("digital", "glitch"), "low",
     ("numpy",), ("digital", "glitch", "signal", "modern"))
_reg("Analog Glitch", "effect_analog_glitch", ("analog", "glitch"), "low",
     ("numpy",), ("analog", "glitch", "signal", "retro"))
_reg("Webcam '95", "effect_webcam_95", ("retro", "digital"), "low",
     ("numpy", "opencv"), ("retro", "digital", "lowres", "y2k"))
_reg("Code Rain", "effect_code_rain", ("digital", "retro", "mono"), "low-medium",
     ("numpy", "opencv"), ("digital", "retro", "mono", "terminal"))
_reg("CRT Power Off", "effect_crt_power_off", ("retro", "crt"), "low",
     ("numpy",), ("retro", "crt", "transition"))
_reg("Scan Smear", "effect_scan_smear", ("signal", "retro"), "low",
     ("numpy", "opencv"), ("signal", "retro", "analog", "smear"))
_reg("Signal Loss", "effect_signal_loss", ("signal", "glitch"), "low",
     ("numpy",), ("signal", "glitch", "digital", "noise"))
_reg("Thermal Noise", "effect_thermal_noise", ("color", "digital"), "low",
     ("numpy",), ("color", "digital", "noise", "thermal"))
_reg("Phosphor Ghost", "effect_phosphor_ghost", ("retro", "crt"), "low",
     ("numpy", "opencv"), ("retro", "crt", "ghost", "signal"))
_reg("Raster Lines", "effect_raster_lines", ("retro", "crt", "signal"), "low",
     ("numpy",), ("retro", "crt", "signal", "scan"))
_reg("Teletext Pattern", "effect_teletext_pattern", ("retro", "print", "signal"), "low",
     ("numpy", "opencv"), ("retro", "print", "signal", "blocky"))
_reg("ASCII Mosaic", "effect_ascii_mosaic", ("print", "retro", "mono"), "low",
     ("numpy", "opencv"), ("print", "retro", "mono", "mosaic"))
_reg("Glyph Grid", "effect_glyph_grid", ("print", "retro"), "low",
     ("numpy", "opencv"), ("print", "retro", "mono", "grid"))

# ── Film / Photography ────────────────────────────────────────────────────
_reg("Vintage Film", "effect_vintage_film", ("film", "analog"), "low",
     ("numpy",), ("film", "analog", "retro", "texture"))
_reg("Overexposed Film", "effect_overexposed_film", ("film", "light"), "low",
     ("numpy", "opencv"), ("film", "light", "soft", "bright"))
_reg("Light Leaks", "light_leak", ("film", "light"), "low",
     ("numpy", "opencv"), ("film", "light", "analog", "retro"), reused=True)
_reg("Film Burn", "effect_film_burn", ("film", "light"), "low",
     ("numpy", "opencv"), ("film", "light", "analog", "retro"))
_reg("Heavy Grain", "grain", ("film", "texture"), "low",
     ("numpy",), ("film", "analog", "retro", "texture"), reused=True)
_reg("Instant Photo", "effect_instant_photo", ("film", "retro"), "low",
     ("numpy",), ("film", "retro", "analog", "photo"))
_reg("Super 8", "effect_super_8", ("film", "analog"), "low",
     ("numpy",), ("film", "analog", "retro", "texture"))
_reg("Cross-Process", "effect_cross_process", ("film", "color"), "low",
     ("numpy",), ("film", "color", "analog", "retro"))
_reg("Sepia Tintype", "effect_sepia_tintype", ("film", "mono", "retro"), "low",
     ("numpy",), ("film", "mono", "retro", "texture"))
_reg("Lumen Print", "effect_lumen_print", ("film", "mono", "light"), "low",
     ("numpy", "opencv"), ("film", "mono", "light", "soft"))
_reg("Light Painting", "effect_light_painting", ("film", "light"), "low-medium",
     ("numpy", "opencv"), ("film", "light", "streak", "analog"))

# ── Color / Light ─────────────────────────────────────────────────────────
_reg("Glam Bloom", "effect_glam_bloom", ("color", "light"), "low",
     ("numpy", "opencv"), ("color", "light", "soft", "glow"))
_reg("Chroma Burn", "effect_chroma_burn", ("color", "light"), "low",
     ("numpy", "opencv"), ("color", "light", "glow", "vivid"))
_reg("Frosted Glass", "effect_frosted_glass", ("color", "texture"), "low",
     ("numpy", "opencv"), ("color", "texture", "soft", "haze"))
_reg("Blue Hour Fog", "effect_blue_hour_fog", ("color", "light"), "low",
     ("numpy", "opencv"), ("color", "light", "haze", "cold"))
_reg("Pastel Mask", "effect_pastel_mask", ("color",), "low",
     ("numpy",), ("color", "soft", "pastel"))
_reg("Solarized Streak", "effect_solarized_streak", ("color", "distortion"), "low",
     ("numpy", "opencv"), ("color", "distortion", "streak", "vivid"))
_reg("Chroma Smear", "effect_chroma_smear", ("color", "glitch"), "low",
     ("numpy", "opencv"), ("color", "glitch", "smear", "digital"))

# ── Print / Graphic ───────────────────────────────────────────────────────
_reg("Pop Art Halftone", "effect_pop_art_halftone", ("print", "graphic"), "low-medium",
     ("numpy", "opencv"), ("print", "graphic", "poster", "comic"))
_reg("Pulp Comic", "effect_pulp_comic", ("print", "graphic"), "low-medium",
     ("numpy", "opencv"), ("print", "graphic", "comic", "ink"))
_reg("70s Magazine", "effect_70s_magazine", ("print", "retro"), "low",
     ("numpy", "opencv"), ("print", "retro", "warm", "poster"))
_reg("Risograph", "effect_risograph", ("print", "graphic"), "low",
     ("numpy",), ("print", "graphic", "duotone", "retro"))
_reg("Stipple Duotone", "effect_stipple_duotone", ("print", "mono"), "low-medium",
     ("numpy", "opencv"), ("print", "mono", "duotone", "texture"))
_reg("Line Hatch", "effect_line_hatch", ("print", "graphic"), "low",
     ("numpy", "opencv"), ("print", "graphic", "ink", "mono"))
_reg("Marker Lines", "effect_marker_lines", ("print", "graphic"), "low",
     ("numpy", "opencv"), ("print", "graphic", "ink", "comic"))
_reg("Hazard Cutout", "effect_hazard_cutout", ("print", "graphic"), "low",
     ("numpy",), ("print", "graphic", "poster", "cutout"))
_reg("Paint Cutout", "effect_paint_cutout", ("print", "graphic"), "low",
     ("numpy", "opencv"), ("print", "graphic", "poster", "cutout"))
_reg("Geo Collage", "effect_geo_collage", ("print", "graphic", "collage"), "low",
     ("numpy",), ("print", "graphic", "collage", "cutout"))
_reg("Marker Scribble", "effect_marker_scribble", ("print", "graphic"), "low",
     ("numpy", "opencv"), ("print", "graphic", "ink", "scribble"))
_reg("Xerox Collage", "effect_xerox_collage", ("print", "mono"), "low",
     ("numpy",), ("print", "mono", "photocopy", "collage"))
_reg("Halftone Fragments", "effect_halftone_fragments", ("print", "graphic"), "low-medium",
     ("numpy", "opencv"), ("print", "graphic", "halftone", "collage"))
_reg("Dot Screen Cut", "effect_dot_screen_cut", ("print", "graphic"), "low",
     ("numpy", "opencv"), ("print", "graphic", "halftone", "cutout"))
_reg("Ink Scribble Fade", "effect_ink_scribble_fade", ("print", "graphic"), "low",
     ("numpy", "opencv"), ("print", "graphic", "ink", "scribble"))
_reg("Crumpled Print", "effect_crumpled_print", ("print", "texture"), "low-medium",
     ("numpy", "opencv"), ("print", "texture", "paper", "collage"))

# ── Production-pack grades / motion ───────────────────────────────────────
_reg("Muted Grade", "effect_muted_grade", ("color", "film"), "low",
     ("numpy", "opencv"), ("color", "film", "subdued", "grade"))
_reg("Subtle Grade", "effect_subtle_grade", ("color",), "low",
     ("numpy", "opencv"), ("color", "subdued", "grade"))
_reg("Slow Zoom", "effect_slow_zoom", ("distortion", "motion"), "low",
     ("numpy", "opencv"), ("distortion", "motion", "camera"))

# ── Distortion / Digital ──────────────────────────────────────────────────
_reg("Strip Warp", "effect_strip_warp", ("distortion", "digital"), "low",
     ("numpy",), ("distortion", "digital", "glitch", "warp"))
_reg("Double Exposure", "effect_double_exposure", ("distortion", "film"), "low",
     ("numpy",), ("distortion", "film", "photo", "collage"))
_reg("Dispersion", "effect_dispersion", ("distortion", "digital"), "low",
     ("numpy",), ("distortion", "digital", "glitch", "color"))
_reg("Photo Weave", "effect_photo_weave", ("distortion", "print"), "low",
     ("numpy",), ("distortion", "print", "collage", "texture"))
_reg("Pixel Drag", "effect_pixel_drag", ("distortion", "digital"), "low",
     ("numpy", "opencv"), ("distortion", "digital", "glitch", "smear"))
_reg("Floppy Mosaic", "effect_floppy_mosaic", ("distortion", "retro"), "low",
     ("numpy", "opencv"), ("distortion", "retro", "lowres", "y2k"))
_reg("Y2K Collage", "effect_y2k_collage", ("distortion", "retro", "collage"), "low-medium",
     ("numpy",), ("distortion", "retro", "collage", "y2k"))
_reg("Maze Contour", "effect_maze_contour", ("distortion", "print"), "low",
     ("numpy", "opencv"), ("distortion", "print", "ink", "mono"))


# name -> callable (NEW implementations only)
LIGHTWEIGHT_EFFECTS: Dict[str, Callable] = {
    name: globals()[spec.implementation]
    for name, spec in EFFECT_SPECS.items()
    if not spec.reused and spec.implementation in globals()
}


def is_lightweight_effect(name: str) -> bool:
    return name in LIGHTWEIGHT_EFFECTS


def apply_lightweight_effect(name: str, frame: np.ndarray, t: float = 0.0,
                             frame_n: int = 0, rng: Any = None,
                             cfg: Any = None) -> Optional[np.ndarray]:
    """Apply a registry effect. Returns float32 (H,W,3) or None if unknown."""
    fn = LIGHTWEIGHT_EFFECTS.get(name)
    if fn is None:
        return None
    if rng is None:
        import random as _random
        rng = _random.Random(1234 + frame_n)
    out = fn(frame, t=t, frame_n=frame_n, rng=rng, cfg=cfg)
    return np.clip(out, 0, 255).astype(np.float32)


def registry_summary() -> Dict[str, Any]:
    costs = {}
    for s in EFFECT_SPECS.values():
        costs[s.estimated_server_cost] = costs.get(s.estimated_server_cost, 0) + 1
    return {
        "total": len(EFFECT_SPECS),
        "new": len(LIGHTWEIGHT_EFFECTS),
        "reused": sum(1 for s in EFFECT_SPECS.values() if s.reused),
        "by_cost": costs,
        "heavy": [n for n, s in EFFECT_SPECS.items()
                  if s.estimated_server_cost not in ("low", "low-medium", "medium")],
    }


# ═══════════════════════════════════════════════════════════════════════════
# 16 FOUR-EFFECT PACKS
# ═══════════════════════════════════════════════════════════════════════════
# Each pack = exactly 4 distinct effects.
# Cost rule: at most ONE low-medium effect, the rest low.
# NOTE: "Chromatic Aberration"/"Heavy Grain"/"Light Leaks" are the REUSED
# upstream effect ids ("chromatic_aberration"/"grain"/"light_leak"), so the
# live compositor handles them directly with no duplicate implementation.

_LW_PACK_DEFS: Dict[str, Tuple[str, ...]] = {
    "vhs_night":       ("VHS Tape", "Chromatic Aberration", "Scan Smear", "Heavy Grain"),
    "crt_terminal":    ("CRT Monitor", "Green Terminal", "Raster Lines", "Phosphor Ghost"),
    "digital_chaos":   ("Digital Glitch", "Pixel Drag", "Chroma Smear", "Signal Loss"),
    "old_film":        ("Vintage Film", "Heavy Grain", "Light Leaks", "Film Burn"),
    "comic_print":     ("Pulp Comic", "Pop Art Halftone", "Line Hatch", "Posterize"),
    "broken_signal":   ("NTSC Broadcast", "Analog Glitch", "Scan Smear", "Thermal Noise"),
    "print_room":      ("Risograph", "Halftone Fragments", "Xerox Collage", "Marker Scribble"),
    "y2k_digital":     ("Y2K Collage", "Webcam '95", "Chromatic Aberration", "Light Painting"),
    # ── 8 additional distinct combinations ───────────────────────────────
    "sepia_archive":   ("Sepia Tintype", "Vintage Film", "Light Leaks", "Crumpled Print"),
    "neon_raster":     ("CRT Monitor", "Dispersion", "Chroma Burn", "Scan Smear"),
    "newsprint":       ("Teletext Pattern", "1-Bit Dither", "Line Hatch", "Posterize"),
    "faded_super8":    ("Super 8", "Light Leaks", "Blue Hour Fog", "Heavy Grain"),
    "glitch_crt":      ("Analog Glitch", "CRT Power Off", "Chromatic Aberration", "Raster Lines"),
    "thermal_webcam":  ("Webcam '95", "Thermal Noise", "Signal Loss", "Floppy Mosaic"),
    "paper_collage":   ("Geo Collage", "Photo Weave", "Dot Screen Cut", "70s Magazine"),
    "darkroom_print":  ("Lumen Print", "Stipple Duotone", "Xerox Collage", "Maze Contour"),
}

# map display name -> effect id the compositor understands
_ID_ALIAS = {
    "Chromatic Aberration": "chromatic_aberration",
    "Heavy Grain": "grain",
    "Light Leaks": "light_leak",
}


def effect_id(name: str) -> str:
    """Registry name -> the id the live compositor applies."""
    if name in _ID_ALIAS:
        return _ID_ALIAS[name]
    spec = EFFECT_SPECS.get(name)
    return name if spec is None else name


def _pack_music_style(eff_ids):
    if any(k in eff_ids for k in ("vhs_night",)):
        return "dark"
    return "cinematic"


def build_lightweight_packs() -> Dict[str, Dict[str, Any]]:
    """Return the 16 packs in the SAME shape as the live PACK_REGISTRY."""
    packs: Dict[str, Dict[str, Any]] = {}
    for pack_id, names in _LW_PACK_DEFS.items():
        ids = [effect_id(n) for n in names]
        packs[pack_id] = {
            "name": pack_id.replace("_", " ").title(),
            "crop_bias": "center",
            "camera_movement": "static",
            "effects": ids,
            # 1.0 -> all four always applied => a genuine 4-effect pack
            "effect_probabilities": {i: 1.0 for i in ids},
            "caption_font": "Montserrat.ttf",
            "caption_color": (255, 255, 255),
            "keyword_color": (255, 200, 100),
            "music_category": "cinematic",
            "sfx_category": "ambient",
            "transition": "crossfade",
            "transition_duration": 0.3,
            "lightweight_pack": True,
            "pack_effects": tuple(names),
            "pack_cost": "low" if not any(
                EFFECT_SPECS[n].estimated_server_cost == "low-medium" for n in names
            ) else "low-medium",
        }
    return packs

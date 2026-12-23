#!/usr/bin/env python3
"""SHINE vintage CRT television screen treatment (standalone component).

Replaces the Polaroid presentation. NOT embedded in packs; does not multiply a
pack's grain/glow/distortion.

Black-bar fix: the source COVER-fits the screen (scaled to fill, centre-cropped)
so it always fills the tube with no letterbox/side bars, preserving aspect ratio
by cropping rather than stretching.

All static, deterministic assets (rounded screen mask, scanline raster, vignette,
soft-edge mask, glow kernel) go through asset_cache with a key that includes
every parameter that shapes them (variant, size, intensity, block/period), so a
cache hit can never return an asset built for different geometry or intensity.

Variants: a = classic, b = vintage colour TV, c = cinematic retro.
"""
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

try:
    from shine.cinematic_engine import asset_cache as _AC
except Exception:                                    # pragma: no cover
    _AC = None


def _cached(kind, params, builder):
    if _AC is None:
        return builder()
    return _AC.get_or_build(kind, params, builder)


# --------------------------------------------------------------- asset builders
def _build_rounded_mask(w, h, radius):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    return m


def _build_scanlines(w, h, period, darkness):
    rows = np.arange(h, dtype=np.float32)[:, None]
    line = np.where((rows % period) == 0, 1.0 - darkness, 1.0)
    return np.repeat(line, w, axis=1)


def _build_vignette(w, h, strength, blur):
    bw, bh = max(4, int(w * blur)), max(4, int(h * blur))
    small = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(small).ellipse([-bw // 4, -bh // 6, bw + bw // 4, bh + bh // 6], fill=255)
    small = small.filter(ImageFilter.GaussianBlur(max(1, int(min(bw, bh) * 0.10))))
    return 1.0 - strength * (1.0 - np.asarray(
        small.resize((w, h), Image.BILINEAR), dtype=np.float32) / 255.0)


def _build_soft_edge(mask):
    return np.asarray(mask.filter(ImageFilter.GaussianBlur(1.2)),
                      dtype=np.float32)[..., None] / 255.0


def _build_glow(mask, spread, amount):
    g = mask.filter(ImageFilter.GaussianBlur(spread))
    return (np.asarray(g, dtype=np.float32)[..., None] / 255.0) * amount


def _build_rgb_edge(w, feather):
    xx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    return np.round(np.clip(np.abs(xx) * 1.9 - 0.75, 0.0, 1.0) ** 1.6
                    * feather).astype(np.int32)


def _build_convex(w, h, lift, curve):
    yy = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    xx = np.linspace(-1, 1, w, dtype=np.float32)[None, :]
    r2 = np.clip(xx * xx + yy * yy, 0, 1)
    return (1.0 - r2)[..., None] * lift, (1.0 - curve * r2)[..., None]


# ------------------------------------------------------------------ geometry
def _geometry(canvas_w, canvas_h):
    def build():
        sw, sh = int(canvas_w * 0.94), int(canvas_h * 0.90)
        return {"sw": sw, "sh": sh,
                "radius": int(min(sw, sh) * 0.055),
                "x": (canvas_w - sw) // 2, "y": (canvas_h - sh) // 2}
    return _cached("crt_geom", (canvas_w, canvas_h), build)


def _cover_fit(src, screen_w, screen_h):
    """Scale to COVER the screen then centre-crop - no letterbox, no stretch."""
    sw, sh = src.size
    scale = max(screen_w / float(sw), screen_h / float(sh))
    nw, nh = int(math.ceil(sw * scale)), int(math.ceil(sh * scale))
    img = src.resize((nw, nh), Image.LANCZOS)
    left, top = (nw - screen_w) // 2, (nh - screen_h) // 2
    return img.crop((left, top, left + screen_w, top + screen_h))


def _rgb_split(arr, edge, feather_max):
    h, w = arr.shape[:2]
    shift = _cached("crt_rgbsplit", (w, feather_max), lambda: _build_rgb_edge(w, feather_max))
    if shift.max() <= 0:
        return arr
    out = arr.copy()
    idx = np.arange(w)[None, :]
    for ch, sgn in ((0, -1), (2, 1)):
        out[:, :, ch] = np.take_along_axis(
            arr[:, :, ch], np.clip(idx + sgn * shift, 0, w - 1), axis=1)
    return out


VARIANTS = {
    #          period sl_dark  vig   glow  split feather  lift curve
    # B keeps its vintage-colour identity via warmer tone + stronger phosphor
    # glow, NOT via heavy fringing: split lowered 0.8 -> 0.35 px.
    "a": (3, 0.15, 0.30, 0.34, 0.0, 0.0, 6.0, 0.05),
    "b": (3, 0.14, 0.30, 0.46, 0.35, 2.6, 6.5, 0.05),
    "c": (4, 0.11, 0.27, 0.30, 0.0, 0.0, 5.0, 0.04),
}


def render_crt(src_img, canvas_w=1920, canvas_h=1080, variant="a"):
    period, sl_dark, vig, glow, split, feather, lift, curve = VARIANTS.get(variant, VARIANTS["a"])
    g = _geometry(canvas_w, canvas_h)
    sw, sh, radius, x, y = g["sw"], g["sh"], g["radius"], g["x"], g["y"]

    arr = np.asarray(_cover_fit(src_img, sw, sh), dtype=np.float32)

    if split > 0:
        arr = _rgb_split(arr, split, max(2.0, sw * 0.009))

    arr *= _cached("crt_scan", (sw, sh, period, sl_dark),
                   lambda: _build_scanlines(sw, sh, period, sl_dark))[..., None]
    arr *= _cached("crt_vig", (sw, sh, round(vig, 3)),
                   lambda: _build_vignette(sw, sh, vig, 0.22))[..., None]
    lift_a, curve_a = _cached("crt_convex", (sw, sh, lift, curve),
                              lambda: _build_convex(sw, sh, lift, curve))
    arr = arr * curve_a + lift_a

    screen = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    mask = _cached("crt_mask", (sw, sh, radius), lambda: _build_rounded_mask(sw, sh, radius))

    canvas = Image.new("RGB", (canvas_w, canvas_h), (9, 9, 11))
    canvas.paste(screen, (x, y))

    full_mask = Image.new("L", (canvas_w, canvas_h), 0)
    full_mask.paste(mask, (x, y))
    glow_arr = _cached("crt_glow", (canvas_w, canvas_h, sw, sh, radius, round(glow, 3)),
                       lambda: _build_glow(full_mask, 22, glow))
    base = np.asarray(canvas, dtype=np.float32) + glow_arr * 34.0

    soft = _cached("crt_softedge", (canvas_w, canvas_h, sw, sh, radius),
                   lambda: _build_soft_edge(full_mask))
    out = base * soft + np.array([9.0, 9.0, 11.0], np.float32) * (1.0 - soft)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def render_crt_a(src, w=1920, h=1080):
    return render_crt(src, w, h, "a")


def render_crt_b(src, w=1920, h=1080):
    return render_crt(src, w, h, "b")


def render_crt_c(src, w=1920, h=1080):
    return render_crt(src, w, h, "c")

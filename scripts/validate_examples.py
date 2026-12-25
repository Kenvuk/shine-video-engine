#!/usr/bin/env python3
"""Validate examples/*/script.json (and examples/presets/*.json) against the documented
/create_video_shorts payload schema. Exit 0 if all valid, 1 otherwise.

Usage: python scripts/validate_examples.py
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
ALLOWED = {"brand", "script", "text", "voice_path", "voice", "background_mode",
           "procedural_style", "pack", "clips_dir", "seconds", "seed"}
BRANDS = {"shine", "soulaware"}
MODES = {"auto", "procedural", "clips", "legacy", "images"}
STYLES = {
    "liquid_gradients", "floating_particles", "geometric_structures", "volumetric_fog",
    "abstract_waveforms", "digital_grids", "fluid_distortions", "glowing_orbs",
    "energy_fields", "atmospheric_light_rays", "organic_flowing_shapes",
    "cinematic_abstract_environments", "neon_fiber_flow", "neon_marbling",
    "neon_splash_paint", "neon_pop_mosaic", "generative",
}
VOICE_PREFIX = "/app/shine_data/"


def check(path: pathlib.Path) -> list[str]:
    errs: list[str] = []
    try:
        p = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"invalid JSON: {exc}"]
    if not isinstance(p, dict):
        return ["payload must be a JSON object"]
    extra = set(p) - ALLOWED
    if extra:
        errs.append(f"undocumented fields: {sorted(extra)}")
    if not (p.get("script") or p.get("text")):
        errs.append("missing required 'script'")
    if "brand" in p and p["brand"] not in BRANDS:
        errs.append(f"brand must be one of {sorted(BRANDS)}")
    mode = p.get("background_mode", "auto")
    if mode not in MODES:
        errs.append(f"background_mode {mode!r} not in {sorted(MODES)}")
    style = p.get("procedural_style")
    if style is not None and style not in STYLES:
        errs.append(f"procedural_style {style!r} not a known style")
    if style is not None and mode not in ("procedural", "auto"):
        errs.append("procedural_style is only used with background_mode=procedural")
    vp = p.get("voice_path")
    if vp is not None:
        if not isinstance(vp, str) or not vp:
            errs.append("voice_path must be a non-empty string")
        elif vp.startswith(VOICE_PREFIX):
            if not (ROOT / "sample_assets" / vp[len(VOICE_PREFIX):]).is_file():
                errs.append(f"voice_path target missing in sample_assets: {vp}")
    if "seconds" in p and not (isinstance(p["seconds"], (int, float)) and p["seconds"] > 0):
        errs.append("seconds must be a positive number")
    if "seed" in p and not isinstance(p["seed"], int):
        errs.append("seed must be an integer")
    return errs


def main() -> int:
    targets = sorted((ROOT / "examples").glob("*/script.json")) + sorted(
        (ROOT / "examples" / "presets").glob("*.json"))
    bad = 0
    for t in targets:
        errs = check(t)
        rel = t.relative_to(ROOT)
        if errs:
            bad += 1
            print(f"FAIL {rel}: " + "; ".join(errs))
        else:
            print(f"OK   {rel}")
    print(f"validated {len(targets)} payload(s), {bad} invalid")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

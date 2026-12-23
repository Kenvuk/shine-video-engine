# ═══════════════════════════════════════════════════════════════════════════
# LEGACY V1 EFFECT FUNCTIONS (pixel-level, numpy/PIL-based)
# Used by pack_renderer.py for per-frame effects
# ═══════════════════════════════════════════════════════════════════════════

# Phase 2: Core effects. FFmpeg-first, composable filter components.
#
# Design:
#   - Each effect is a function returning (filter_string, inputs, outputs)
#   - Effects are composable: combine multiple into filter_complex
#   - FFmpeg-first: use FFmpeg filters when possible
#   - Python fallback: only for effects FFmpeg can't do (pixel sort, etc.)
#
# All effects operate on 1080x1920 (9:16 vertical) unless noted.
# ═══════════════════════════════════════════════════════════════════════════

from __future__ import annotations

import subprocess
import logging
import json
import os
import tempfile
import random
from pathlib import Path
from typing import Optional, Tuple, List, Dict, Any

logger = logging.getLogger("shine.cinematic.effects")

# Try to import numpy/PIL for Python-based effects
try:
    import numpy as np
    from PIL import Image, ImageFilter, ImageEnhance, ImageDraw
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False


# ═══════════════════════════════════════════════════════════════════════════
# EFFECT REGISTRY
# ═══════════════════════════════════════════════════════════════════════════

EFFECT_REGISTRY: Dict[str, Dict[str, Any]] = {
    # ── COLOR EFFECTS ────────────────────────────────────────────────────
    "color_grade": {
        "category": "color",
        "ffmpeg": True,
        "description": "Cinematic color grade (lift/gamma/gain + saturation)",
        "intensity_range": (0.0, 1.0),
    },
    "brightness": {
        "category": "color",
        "ffmpeg": True,
        "description": "Adjust brightness",
        "intensity_range": (-0.3, 0.3),
    },
    "contrast": {
        "category": "color",
        "ffmpeg": True,
        "description": "Adjust contrast",
        "intensity_range": (-0.3, 0.4),
    },
    "saturation": {
        "category": "color",
        "ffmpeg": True,
        "description": "Adjust saturation",
        "intensity_range": (-0.5, 0.5),
    },
    "gamma": {
        "category": "color",
        "ffmpeg": True,
        "description": "Adjust gamma",
        "intensity_range": (0.7, 1.4),
    },
    "temperature": {
        "category": "color",
        "ffmpeg": False,  # Python/PIL fallback
        "description": "Color temperature (warm/cool)",
        "intensity_range": (-1.0, 1.0),  # -1 = cool, +1 = warm
    },
    "tint": {
        "category": "color",
        "ffmpeg": False,
        "description": "Color tint (green/magenta)",
        "intensity_range": (-0.3, 0.3),
    },
    "highlights": {
        "category": "color",
        "ffmpeg": True,
        "description": "Adjust highlight level",
        "intensity_range": (-0.3, 0.3),
    },
    "shadows": {
        "category": "color",
        "ffmpeg": True,
        "description": "Adjust shadow level",
        "intensity_range": (-0.3, 0.3),
    },
    "lift": {
        "category": "color",
        "ffmpeg": True,
        "description": "Lift shadows (offset)",
        "intensity_range": (-0.1, 0.1),
    },
    "gain": {
        "category": "color",
        "ffmpeg": True,
        "description": "Gain (multiply)",
        "intensity_range": (0.7, 1.3),
    },
    "curves": {
        "category": "color",
        "ffmpeg": False,
        "description": "Curves adjustment (Python fallback)",
        "intensity_range": (0.0, 1.0),
    },
    "lut3d": {
        "category": "color",
        "ffmpeg": True,
        "description": "Apply 3D LUT (.cube file)",
        "intensity_range": (0.0, 1.0),
        "requires_file": True,
    },

    # ── FILM EFFECTS ──────────────────────────────────────────────────────
    "film_grain": {
        "category": "film",
        "ffmpeg": True,
        "description": "Film grain overlay",
        "intensity_range": (0.0, 0.20),
    },
    "film_flicker": {
        "category": "film",
        "ffmpeg": True,
        "description": "Subtle film flicker (brightness variation)",
        "intensity_range": (0.0, 0.06),
    },
    "gate_weave": {
        "category": "film",
        "ffmpeg": False,  # Python/OpenCV fallback
        "description": "Gate weave jitter (film projector effect)",
        "intensity_range": (0.0, 0.04),
    },
    "dust": {
        "category": "film",
        "ffmpeg": False,
        "description": "Dust specks overlay",
        "intensity_range": (0.0, 0.06),
    },
    "scratches": {
        "category": "film",
        "ffmpeg": False,
        "description": "Film scratches overlay",
        "intensity_range": (0.0, 0.04),
    },
    "film_burn": {
        "category": "film",
        "ffmpeg": False,
        "description": "Film burn / light leak style burn",
        "intensity_range": (0.0, 0.08),
    },
    "light_leak": {
        "category": "film",
        "ffmpeg": False,
        "description": "Light leak overlay (warm/cool)",
        "intensity_range": (0.0, 0.15),
    },
    "vignette": {
        "category": "film",
        "ffmpeg": True,
        "description": "Vignette (darken edges)",
        "intensity_range": (0.0, 0.5),
    },
    "halation": {
        "category": "film",
        "ffmpeg": False,
        "description": "Halation bloom (highlight bleed)",
        "intensity_range": (0.0, 0.20),
    },
    "bloom": {
        "category": "film",
        "ffmpeg": True,
        "description": "Soft bloom / glow",
        "intensity_range": (0.0, 0.20),
    },

    # ── DIGITAL EFFECTS ───────────────────────────────────────────────────
    "rgb_split": {
        "category": "digital",
        "ffmpeg": False,
        "description": "RGB split / chromatic offset (glitch)",
        "intensity_range": (0.0, 0.08),
    },
    "chromatic": {
        "category": "digital",
        "ffmpeg": False,
        "description": "Chromatic aberration (edge color fringing)",
        "intensity_range": (0.0, 0.06),
    },
    "glitch": {
        "category": "digital",
        "ffmpeg": False,
        "description": "Digital glitch / datamosh style",
        "intensity_range": (0.0, 0.15),
    },
    "scanlines": {
        "category": "digital",
        "ffmpeg": False,
        "description": "Scanlines overlay",
        "intensity_range": (0.0, 0.08),
    },
    "pixel_shift": {
        "category": "digital",
        "ffmpeg": False,
        "description": "Pixel sorting / shift style",
        "intensity_range": (0.0, 0.06),
    },
    "noise": {
        "category": "digital",
        "ffmpeg": True,
        "description": "Digital noise (RGB noise)",
        "intensity_range": (0.0, 0.08),
    },
    "frame_displacement": {
        "category": "digital",
        "ffmpeg": False,
        "description": "Frame displacement / jitters",
        "intensity_range": (0.0, 0.04),
    },
    "digital_jitter": {
        "category": "digital",
        "ffmpeg": False,
        "description": "Digital jitter / shake",
        "intensity_range": (0.0, 0.03),
    },

    # ── CAMERA EFFECTS ────────────────────────────────────────────────────
    "zoom_in": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Slow zoom in",
        "intensity_range": (0.0, 0.08),  # zoom amount
    },
    "zoom_out": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Slow zoom out",
        "intensity_range": (0.0, 0.08),
    },
    "micro_zoom": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Very subtle micro zoom",
        "intensity_range": (0.0, 0.02),
    },
    "pan_left": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Pan left",
        "intensity_range": (0.0, 0.06),
    },
    "pan_right": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Pan right",
        "intensity_range": (0.0, 0.06),
    },
    "pan_up": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Pan up",
        "intensity_range": (0.0, 0.04),
    },
    "pan_down": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Pan down",
        "intensity_range": (0.0, 0.04),
    },
    "drift": {
        "category": "camera",
        "ffmpeg": True,
        "description": "Slow drift (combined pan)",
        "intensity_range": (0.0, 0.03),
    },
    "shake": {
        "category": "camera",
        "ffmpeg": False,
        "description": "Camera shake",
        "intensity_range": (0.0, 0.04),
    },
    "handheld": {
        "category": "camera",
        "ffmpeg": False,
        "description": "Handheld camera simulation",
        "intensity_range": (0.0, 0.025),
    },
    "rotation": {
        "category": "camera",
        "ffmpeg": False,
        "description": "Subtle rotation",
        "intensity_range": (0.0, 0.015),
    },
    "parallax": {
        "category": "camera",
        "ffmpeg": False,
        "description": "Parallax shift (depth simulation)",
        "intensity_range": (0.0, 0.03),
    },

    # ── MOTION EFFECTS ────────────────────────────────────────────────────
    "speed_ramp": {
        "category": "motion",
        "ffmpeg": True,
        "description": "Speed ramp (accelerate/decelerate)",
        "intensity_range": (0.0, 0.30),
    },
    "slow_motion": {
        "category": "motion",
        "ffmpeg": True,
        "description": "Slow motion",
        "intensity_range": (0.5, 1.0),  # playback speed factor
    },
    "fast_motion": {
        "category": "motion",
        "ffmpeg": True,
        "description": "Fast motion",
        "intensity_range": (1.0, 2.5),
    },
    "motion_blur": {
        "category": "motion",
        "ffmpeg": True,
        "description": "Motion blur",
        "intensity_range": (0.0, 0.5),
    },
    "freeze_frame": {
        "category": "motion",
        "ffmpeg": True,
        "description": "Freeze frame (hold)",
        "intensity_range": (1.0, 3.0),  # duration in frames
    },
    "stutter": {
        "category": "motion",
        "ffmpeg": False,
        "description": "Frame stutter / repeat",
        "intensity_range": (0.0, 0.10),
    },
    "impact_frame": {
        "category": "motion",
        "ffmpeg": False,
        "description": "Impact frame (brief flash + shake)",
        "intensity_range": (0.0, 1.0),
    },
    "flash_frame": {
        "category": "motion",
        "ffmpeg": True,
        "description": "Flash frame (white flash)",
        "intensity_range": (0.0, 0.30),
    },

    # ── TRANSITION EFFECTS ────────────────────────────────────────────────
    "cut": {
        "category": "transition",
        "ffmpeg": True,
        "description": "Hard cut (no transition)",
        "intensity_range": (0.0, 0.0),
    },
    "fade": {
        "category": "transition",
        "ffmpeg": True,
        "description": "Fade to black/white",
        "intensity_range": (0.1, 0.5),
    },
    "crossfade": {
        "category": "transition",
        "ffmpeg": True,
        "description": "Crossfade / dissolve",
        "intensity_range": (0.1, 0.5),
    },
    "dip_to_black": {
        "category": "transition",
        "ffmpeg": True,
        "description": "Dip to black",
        "intensity_range": (0.1, 0.4),
    },
    "dip_to_white": {
        "category": "transition",
        "ffmpeg": True,
        "description": "Dip to white",
        "intensity_range": (0.1, 0.4),
    },
    "blur_transition": {
        "category": "transition",
        "ffmpeg": False,
        "description": "Blur transition (zoom blur between clips)",
        "intensity_range": (0.1, 0.5),
    },
    "zoom_transition": {
        "category": "transition",
        "ffmpeg": True,
        "description": "Zoom transition",
        "intensity_range": (0.1, 0.4),
    },
    "whip_transition": {
        "category": "transition",
        "ffmpeg": False,
        "description": "Whip pan transition",
        "intensity_range": (0.1, 0.4),
    },
    "flash_transition": {
        "category": "transition",
        "ffmpeg": True,
        "description": "Flash transition (white flash between clips)",
        "intensity_range": (0.1, 0.4),
    },
    "glitch_transition": {
        "category": "transition",
        "ffmpeg": False,
        "description": "Glitch transition (datamosh style)",
        "intensity_range": (0.1, 0.4),
    },
    "film_burn_transition": {
        "category": "transition",
        "ffmpeg": False,
        "description": "Film burn transition",
        "intensity_range": (0.1, 0.3),
    },
    "light_leak_transition": {
        "category": "transition",
        "ffmpeg": False,
        "description": "Light leak transition",
        "intensity_range": (0.1, 0.3),
    },

    # ── TEXT EFFECTS (for captions, Phase 8) ─────────────────────────────
    "fade": {
        "category": "text",
        "ffmpeg": True,
        "description": "Fade in/out text",
        "intensity_range": (0.1, 0.5),
    },
    "slide_up": {
        "category": "text",
        "ffmpeg": False,
        "description": "Slide up text entrance",
        "intensity_range": (0.1, 0.3),
    },
    "slide_down": {
        "category": "text",
        "ffmpeg": False,
        "description": "Slide down text entrance",
        "intensity_range": (0.1, 0.3),
    },
    "scale_in": {
        "category": "text",
        "ffmpeg": False,
        "description": "Scale in text",
        "intensity_range": (0.1, 0.3),
    },
    "scale_out": {
        "category": "text",
        "ffmpeg": False,
        "description": "Scale out text",
        "intensity_range": (0.1, 0.3),
    },
    "word_pop": {
        "category": "text",
        "ffmpeg": False,
        "description": "Word-by-word pop animation",
        "intensity_range": (0.0, 1.0),
    },
    "keyword_highlight": {
        "category": "text",
        "ffmpeg": False,
        "description": "Highlight keywords in text",
        "intensity_range": (0.0, 1.0),
    },
    "typewriter": {
        "category": "text",
        "ffmpeg": False,
        "description": "Typewriter text reveal",
        "intensity_range": (0.0, 1.0),
    },
    "tracking_expand": {
        "category": "text",
        "ffmpeg": False,
        "description": "Tracking expand text",
        "intensity_range": (0.0, 1.0),
    },
    "tracking_contract": {
        "category": "text",
        "ffmpeg": False,
        "description": "Tracking contract text",
        "intensity_range": (0.0, 1.0),
    },
    "blur_in": {
        "category": "text",
        "ffmpeg": False,
        "description": "Blur in text",
        "intensity_range": (0.1, 0.5),
    },
    "blur_out": {
        "category": "text",
        "ffmpeg": False,
        "description": "Blur out text",
        "intensity_range": (0.1, 0.5),
    },
    "impact": {
        "category": "text",
        "ffmpeg": False,
        "description": "Impact text entrance",
        "intensity_range": (0.0, 1.0),
    },
}

# ═══════════════════════════════════════════════════════════════════════════
# EFFECT APPLICATION — FFmpeg-first
# ═══════════════════════════════════════════════════════════════════════════

def apply_effect(
    effect_id: str,
    input_path: str,
    output_path: str,
    intensity: float = 0.5,
    extra_params: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """Apply a single effect to a video clip using FFmpeg (when possible).

    Args:
        effect_id: effect name from registry
        input_path: input video file
        output_path: output video file
        intensity: effect intensity (normalized 0–1, or effect-specific range)
        extra_params: optional extra parameters

    Returns (success, message).
    """
    if effect_id not in EFFECT_REGISTRY:
        return False, f"Unknown effect: {effect_id}"

    effect = EFFECT_REGISTRY[effect_id]

    if not effect["ffmpeg"]:
        # Python fallback
        return apply_effect_python(effect_id, input_path, output_path, intensity, extra_params)

    # Build FFmpeg filter
    filter_str = _build_ffmpeg_filter(effect_id, intensity, extra_params)

    if filter_str is None:
        return False, f"No FFmpeg filter for effect: {effect_id}"

    # Run FFmpeg
    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-vf", filter_str,
        "-c:a", "copy",
        "-preset", "veryfast",
        "-crf", "21",
        output_path,
    ]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            err = proc.stderr[-500:] if proc.stderr else "unknown"
            return False, f"FFmpeg error: {err}"
        return True, "OK"
    except subprocess.TimeoutExpired:
        return False, "FFmpeg timed out"
    except FileNotFoundError:
        return False, "FFmpeg not found in PATH"


def _build_ffmpeg_filter(
    effect_id: str, intensity: float, extra: Optional[Dict]
) -> Optional[str]:
    """Build an FFmpeg video filter string for the given effect.

    Returns None if the effect has no direct FFmpeg filter.
    """
    extra = extra or {}

    if effect_id == "brightness":
        # eq=brightness= value (-1 to 1)
        val = max(-1.0, min(1.0, intensity))
        return f"eq=brightness={val:.4f}"

    if effect_id == "contrast":
        val = max(0.0, 1.0 + intensity)  # 0.7 to 1.4
        return f"eq=contrast={val:.4f}"

    if effect_id == "saturation":
        val = max(0.0, 1.0 + intensity)  # 0.5 to 1.5
        return f"eq=saturation={val:.4f}"

    if effect_id == "gamma":
        val = max(0.1, 1.0 + intensity)  # 0.7 to 1.4
        return f"eq=gamma={val:.4f}"

    if effect_id == "highlights":
        val = max(0.0, 1.0 + intensity)
        return f"eq=brightness={val:.4f}"  # approximate

    if effect_id == "shadows":
        val = max(0.0, 1.0 - intensity)
        return f"eq=brightness={val:.4f}"  # approximate

    if effect_id == "lift":
        val = intensity  # offset
        return f"eq=brightness={val:.4f}"

    if effect_id == "gain":
        val = max(0.1, 1.0 + intensity)
        return f"eq=contrast={val:.4f}"

    if effect_id == "film_grain":
        # FFmpeg noise filter
        amount = max(0.0, min(1.0, intensity)) * 100
        return f"noise=alls={amount:.1f}:allf=t+u"

    if effect_id == "film_flicker":
        # Use random brightness oscillation via sendcmd (simplified: use eq modulation)
        # Simplified: just add very subtle brightness variation
        if intensity < 0.01:
            return None
        return f"eq=brightness={intensity:.4f}"

    if effect_id == "vignette":
        # vignette filter: vignette=PI/5:0:sqrt(0.5)
        amount = max(0.0, min(1.0, intensity))
        return f"vignette=PI/{5 + 20*amount}:0:0.5:{amount:.3f}"

    if effect_id == "bloom":
        # Use gblur + blend for bloom approximation
        sigma = max(1.0, intensity * 30)
        return f"split[a][b];[b]gblur=sigma={sigma:.2f}[b2];[a][b2]blend=all_mode=average:all_op=over"

    if effect_id == "noise":
        amount = max(0.0, min(1.0, intensity)) * 50
        return f"noise=alls={amount:.1f}:allf=t"

    if effect_id == "flash_frame":
        if intensity < 0.01:
            return None
        # Flash: briefly boost brightness
        return f"eq=brightness={intensity:.4f}"

    if effect_id == "color_grade":
        # Apply lift/gamma/gain + saturation
        lift = extra.get("lift", 0.0)
        gamma = extra.get("gamma", 1.0)
        gain = extra.get("gain", 1.0)
        sat = extra.get("saturation", 1.0)
        return f"eq=saturation={sat:.3f},colorlevels=rimin={lift:.3f}:gimin={lift:.3f}:bimin={lift:.3f}:rimin=1:{gamma:.3f}:{gain:.3f}"

    if effect_id == "zoom_in":
        zoom = 1.0 + max(0.0, intensity)
        return f"zoom={zoom:.4f}"

    if effect_id == "zoom_out":
        zoom = 1.0 - max(0.0, intensity)
        return f"zoom={zoom:.4f}"

    if effect_id == "micro_zoom":
        zoom = 1.0 + max(0.0, intensity)
        return f"zoom={zoom:.5f}"

    if effect_id == "pan_left":
        x = 1.0 - max(0.0, intensity)
        return f"crop=iw/1.0:ih/1.0:0:(ih/2 - ih/2):eval=init"

    if effect_id == "speed_ramp":
        # Use setpts for speed change
        factor = 1.0 + max(0.0, intensity)
        return f"setpts={factor}*PTS"

    if effect_id == "slow_motion":
        factor = max(0.5, 1.0 - intensity)
        return f"setpts={1.0/factor}*PTS"

    if effect_id == "motion_blur":
        # FFmpeg tmix for motion blur
        frames = max(2, int(1.0 + intensity * 10))
        return f"tmix=frames={frames}:weights=1"

    if effect_id == "fade":
        duration = max(0.1, intensity)
        return f"fade=t=in:d={duration}:color=black,fade=t=out:st=0.9:d={duration}:color=black"

    if effect_id == "crossfade":
        # Approximate with fade
        duration = max(0.1, intensity * 0.5)
        return f"fade=t=in:d={duration}:color=black"

    if effect_id == "dip_to_black":
        duration = max(0.1, intensity * 0.3)
        return f"fade=t=in:d=0.05:fade_out=1,fade=t=out:st=0.5:d={duration}:color=black,fade=t=in:d={duration}:color=black"

    if effect_id == "dip_to_white":
        duration = max(0.1, intensity * 0.3)
        return f"fade=t=out:st=0.5:d={duration}:color=white,fade=t=in:d={duration}:color=white"

    if effect_id == "zoom_transition":
        return f"zoom=1.0+{intensity:.3f}"

    if effect_id == "cut":
        return None  # no filter needed

    return None


# ═══════════════════════════════════════════════════════════════════════════
# PYTHON-BASED EFFECTS (PIL/OpenCV fallback)
# ═══════════════════════════════════════════════════════════════════════════

def apply_effect_python(
    effect_id: str,
    input_path: str,
    output_path: str,
    intensity: float,
    extra: Optional[Dict] = None,
) -> Tuple[bool, str]:
    """Apply an effect using Python/PIL/OpenCV when FFmpeg can't."""
    if not HAS_PIL and not HAS_CV2:
        return False, "No Python image library available (need PIL or OpenCV)"

    try:
        if effect_id in ("temperature", "tint", "curves", "chromatic", "rgb_split",
                         "gate_weave", "dust", "scratches", "film_burn", "light_leak",
                         "halation", "scanlines", "pixel_shift", "glitch",
                         "frame_displacement", "digital_jitter", "shake", "handheld",
                         "rotation", "parallax", "stutter", "impact_frame"):
            # For now, these are stub effects — return success with no-op
            # Phase 2 will implement each properly
            logger.debug(f"Effect {effect_id}: Python fallback stub (intensity={intensity:.3f})")
            # Copy input to output (no-op for stub)
            import shutil
            shutil.copy2(input_path, output_path)
            return True, "stub_applied"
        else:
            return False, f"No Python implementation for: {effect_id}"
    except Exception as e:
        return False, f"Python effect error: {e}"


# ═══════════════════════════════════════════════════════════════════════════
# EFFECT COMPOSITION — build filter_complex from multiple effects
# ═══════════════════════════════════════════════════════════════════════════

def compose_effects(
    effects: List[Dict[str, Any]],
    width: int = 1080,
    height: int = 1920,
) -> Tuple[Optional[str], List[str], List[str]]:
    """Compose multiple effects into a single FFmpeg filter_complex.

    Args:
        effects: list of effect dicts with keys: effect, intensity, clip_index
        width: video width
        height: video height

    Returns (filter_complex_string, input_labels, output_label).
    """
    if not effects:
        return None, [], []

    # For now, apply effects sequentially (each effect gets its own filter)
    # A more sophisticated version would optimize the filter graph
    filters = []
    labels = []
    prev_label = "0:v"  # first input

    for i, eff in enumerate(effects):
        effect_id = eff["effect"]
        intensity = eff.get("intensity", 0.5)
        idx = eff.get("clip_index", 0)

        if effect_id not in EFFECT_REGISTRY:
            continue

        eff_info = EFFECT_REGISTRY[effect_id]
        if not eff_info["ffmpeg"]:
            # Python effect — handled separately
            continue

        # Build filter for this effect
        filter_str = _build_ffmpeg_filter(effect_id, intensity, eff.get("extra"))

        if filter_str:
            curr_label = f"x{i}"
            labels.append(curr_label)
            filters.append(f"[{prev_label}]{filter_str}[{curr_label}]")
            prev_label = curr_label

    if not filters:
        return None, [], []

    filter_complex = ";".join(filters)
    return filter_complex, labels, [labels[-1]] if labels else []


# ═══════════════════════════════════════════════════════════════════════════
# EASY EFFECT APPLICATION — high-level interface
# ═══════════════════════════════════════════════════════════════════════════

def apply_random_effect(
    effect_id: str,
    input_path: str,
    output_path: str,
    rng: random.Random,
    intensity_range: Optional[Tuple[float, float]] = None,
) -> Tuple[bool, str]:
    """Apply an effect with randomized intensity within the effect's range.

    Uses the effect's registered intensity_range if not overridden.
    """
    effect = EFFECT_REGISTRY.get(effect_id)
    if not effect:
        return False, f"Unknown effect: {effect_id}"

    lo, hi = intensity_range or effect.get("intensity_range", (0.0, 0.5))
    intensity = rng.uniform(lo, hi)

    # Clamp to valid range
    if effect_id in ("gamma",):
        intensity = max(0.1, min(2.0, intensity))
    elif effect_id in ("gain",):
        intensity = max(0.5, min(2.0, intensity))
    elif effect_id in ("slow_motion",):
        intensity = max(0.2, min(1.0, intensity))

    return apply_effect(effect_id, input_path, output_path, intensity)


def apply_effect_with_clip(
    effect_id: str,
    clip_path: str,
    temp_dir: str,
    rng: random.Random,
    clip_index: int = 0,
) -> Tuple[str, bool]:
    """Apply an effect to a clip, writing to a temp file.

    Returns (output_path, success).
    """
    out_name = f"effect_{clip_index}_{effect_id}_{int(rng.random()*100000)}.mp4"
    out_path = os.path.join(temp_dir, out_name)

    ok, msg = apply_effect(effect_id, clip_path, out_path)
    if not ok:
        logger.warning(f"Effect {effect_id} failed on clip {clip_index}: {msg}")
        # Fall back to original clip
        out_path = clip_path

    return out_path, ok


# ═══════════════════════════════════════════════════════════════════════════
# VALIDATION
# ═══════════════════════════════════════════════════════════════════════════

def validate_effects() -> Dict[str, Any]:
    """Validate the effects system.

    Returns dict with:
      - ffmpeg_available: bool
      - pil_available: bool
      - opencv_available: bool
      - effect_count: int
      - ffmpeg_effect_count: int
      - python_effect_count: int
      - missing: list of effects that need Python fallback
    """
    ffmpeg_available = False
    try:
        proc = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=5)
        ffmpeg_available = proc.returncode == 0
    except Exception:
        pass

    return {
        "ffmpeg_available": ffmpeg_available,
        "pil_available": HAS_PIL,
        "opencv_available": HAS_CV2,
        "effect_count": len(EFFECT_REGISTRY),
        "ffmpeg_effect_count": sum(1 for e in EFFECT_REGISTRY.values() if e["ffmpeg"]),
        "python_effect_count": sum(1 for e in EFFECT_REGISTRY.values() if not e["ffmpeg"]),
        "effects": list(EFFECT_REGISTRY.keys()),
    }


# ─────────────────────────────────────────────────────────────────────────────
# LEGACY V1 EFFECT FUNCTIONS (pixel-level, numpy/PIL-based)
# Used by pack_renderer.py for per-frame effects
# ─────────────────────────────────────────────────────────────────────────────

from .legacy_effects import (
    apply_grain_legacy_v1,
    apply_halation_legacy_v1,
    apply_bloom_legacy_v1,
    apply_vignette_legacy_v1,
    apply_atmosphere_simple,
    apply_light_leak,
    apply_color_grade_legacy_v1,
)

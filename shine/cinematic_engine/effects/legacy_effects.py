# ═══════════════════════════════════════════════════════════════════════════
# SHINE — Cinematic Engine: Python Effect Functions (Legacy v1)
# ═══════════════════════════════════════════════════════════════════════════
# These are the actual pixel-level effect functions used by the pack renderer.
# Each takes a numpy uint8 RGB array (H, W, 3) and returns the same shape.
# ═══════════════════════════════════════════════════════════════════════════

from __future__ import annotations

import numpy as np
from typing import Optional, Tuple, Any
from PIL import Image, ImageFilter, ImageDraw


# ─────────────────────────────────────────────────────────────────────────────
# GRAIN
# ─────────────────────────────────────────────────────────────────────────────

def apply_grain_legacy_v1(
    frame: np.ndarray,
    intensity: float = 0.2,
    size: int = 1,
    rng: Optional[np.random.RandomState] = None,
) -> Optional[np.ndarray]:
    """Add film grain noise to frame.

    Args:
        frame: uint8 RGB array (H, W, 3)
        intensity: 0.0-1.0 (0.15-0.35 is typical for film look)
        size: grain particle size (1 = fine, 2 = coarse)
        rng: optional RandomState for reproducibility

    Returns:
        Modified frame or None on error.
    """
    try:
        if intensity <= 0.001:
            return frame.copy()
        if rng is None:
            rng = np.random.RandomState()
        h, w = frame.shape[:2]
        # Generate noise
        noise = rng.normal(0, intensity * 40, (h, w, 1)).astype(np.float32)
        if size > 1:
            # Coarser grain: repeat pixels
            noise = np.kron(noise, np.ones((size, size, 1)))
            noise = noise[:h, :w, :]
        result = frame.astype(np.float32) + noise
        result = np.clip(result, 0, 255).astype(np.uint8)
        return result
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# HALATION
# ─────────────────────────────────────────────────────────────────────────────

def apply_halation_legacy_v1(
    frame: np.ndarray,
    intensity: float = 0.3,
    threshold: float = 0.65,
    blur_radius: int = 8,
    tint_color: Optional[Tuple[int, int, int]] = None,
) -> Optional[np.ndarray]:
    """Film halation: glow around bright areas.

    Args:
        frame: uint8 RGB array (H, W, 3)
        intensity: 0.0-1.0
        threshold: brightness threshold (0.0-1.0, as fraction of 255)
        blur_radius: Gaussian blur radius for the bloom
        tint_color: RGB tuple for the halation tint (None = warm gold default)

    Returns:
        Modified frame or None on error.
    """
    try:
        if intensity <= 0.001:
            return frame.copy()

        if tint_color is None:
            tint_color = (255, 220, 180)  # warm gold default

        h, w = frame.shape[:2]
        # Convert to luminance
        lum = frame.astype(np.float32).mean(axis=2)
        max_lum = lum.max() + 1e-6
        norm_lum = lum / max_lum

        # Create mask for bright areas
        mask = (norm_lum > threshold).astype(np.float32)
        if mask.sum() < 10:
            return frame.copy()

        # Blur the mask
        mask_img = Image.fromarray((mask * 255).astype(np.uint8), mode='L')
        mask_img = mask_img.filter(ImageFilter.GaussianBlur(blur_radius))
        mask_blur = np.array(mask_img).astype(np.float32) / 255.0

        # Create tint overlay
        tint = np.zeros_like(frame, dtype=np.float32)
        tint[:, :, 0] = tint_color[0]
        tint[:, :, 1] = tint_color[1]
        tint[:, :, 2] = tint_color[2]

        # Apply halation
        mask_3d = np.dstack([mask_blur] * 3)
        halation_add = tint * mask_3d * intensity * 0.5

        result = frame.astype(np.float32) + halation_add
        result = np.clip(result, 0, 255).astype(np.uint8)
        return result
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# BLOOM
# ─────────────────────────────────────────────────────────────────────────────

def apply_bloom_legacy_v1(
    frame: np.ndarray,
    intensity: float = 0.15,
    threshold: float = 0.55,
    blur_radius: int = 12,
) -> Optional[np.ndarray]:
    """Soft bloom/glow on bright areas.

    Args:
        frame: uint8 RGB array (H, W, 3)
        intensity: 0.0-1.0
        threshold: brightness threshold
        blur_radius: Gaussian blur radius

    Returns:
        Modified frame or None on error.
    """
    try:
        if intensity <= 0.001:
            return frame.copy()

        h, w = frame.shape[:2]
        lum = frame.astype(np.float32).mean(axis=2)
        max_lum = lum.max() + 1e-6
        norm_lum = lum / max_lum

        mask = (norm_lum > threshold).astype(np.float32)
        if mask.sum() < 10:
            return frame.copy()

        mask_img = Image.fromarray((mask * 255).astype(np.uint8), mode='L')
        mask_img = mask_img.filter(ImageFilter.GaussianBlur(blur_radius))
        mask_blur = np.array(mask_img).astype(np.float32) / 255.0

        # Extract bright areas and blur them
        bright = frame.astype(np.float32) * np.dstack([mask_blur] * 3)
        bright_blur = np.array(
            Image.fromarray(np.clip(bright, 0, 255).astype(np.uint8)).filter(
                ImageFilter.GaussianBlur(blur_radius)
            )
        ).astype(np.float32)

        result = frame.astype(np.float32) + bright_blur * intensity * 0.3
        result = np.clip(result, 0, 255).astype(np.uint8)
        return result
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# VIGNETTE
# ─────────────────────────────────────────────────────────────────────────────

def apply_vignette_legacy_v1(
    frame: np.ndarray,
    intensity: float = 0.3,
) -> Optional[np.ndarray]:
    """Darken edges of frame (vignette).

    Args:
        frame: uint8 RGB array (H, W, 3)
        intensity: 0.0-1.0 (0.2-0.4 typical)

    Returns:
        Modified frame or None on error.
    """
    try:
        if intensity <= 0.001:
            return frame.copy()

        h, w = frame.shape[:2]
        y, x = np.ogrid[:h, :w]
        cx, cy = w / 2.0, h / 2.0
        dx = (x - cx) / (w / 2.0)
        dy = (y - cy) / (h / 2.0)
        dist = np.sqrt(dx * dx + dy * dy)
        vignette = np.clip(1.0 - dist * intensity * 1.2, 0.0, 1.0)
        vignette = np.dstack([vignette] * 3)
        result = (frame.astype(np.float32) * vignette).astype(np.uint8)
        return result
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# ATMOSPHERE
# ─────────────────────────────────────────────────────────────────────────────

def apply_atmosphere_simple(
    frame: np.ndarray,
    atype: str = "haze",
    intensity: float = 0.15,
    color: Optional[Tuple[int, int, int]] = None,
    density: float = 0.2,
    seed: int = 42,
    time: float = 0.0,
) -> Optional[np.ndarray]:
    """Add atmospheric effects: haze, particles, dust.

    Args:
        frame: uint8 RGB array (H, W, 3)
        atype: haze | particles | dust | haze+particles
        intensity: 0.0-1.0
        color: RGB tuple (None = white/gray)
        density: particle density
        seed: random seed
        time: current time (for animation)

    Returns:
        Modified frame or None on error.
    """
    try:
        if intensity <= 0.001:
            return frame.copy()

        if color is None:
            color = (60, 50, 30)  # Warm dark haze (preserves gold tones)

        h, w = frame.shape[:2]
        rng = np.random.RandomState(seed + int(time * 100))

        result = frame.astype(np.float32)

        if atype in ("haze", "haze+particles"):
            # Haze: subtle color overlay with vertical gradient
            haze_color = np.array(color, dtype=np.float32) / 255.0
            y_gradient = np.linspace(0, 1, h).reshape(h, 1, 1)
            haze = haze_color * intensity * 0.15 * (1.0 - y_gradient * 0.5)
            result = result * (1.0 - intensity * 0.08) + haze * 255.0 * intensity * 0.12

        if atype in ("particles", "haze+particles"):
            # Particles: small bright dots
            num_particles = int(h * w * density * intensity * 0.01)
            for _ in range(min(num_particles, 200)):
                px = rng.randint(0, w)
                py = rng.randint(0, h)
                size = rng.randint(1, 3)
                brightness = rng.uniform(0.3, 1.0) * intensity
                for dy in range(-size, size + 1):
                    for dx in range(-size, size + 1):
                        if abs(dx) <= size and abs(dy) <= size:
                            ny, nx = py + dy, px + dx
                            if 0 <= ny < h and 0 <= nx < w:
                                dist = np.sqrt(dx*dx + dy*dy)
                                if dist <= size:
                                    alpha = (1.0 - dist / (size + 1)) * brightness * 0.3
                                    result[ny, nx, 0] += color[0] / 255.0 * alpha * 255
                                    result[ny, nx, 1] += color[1] / 255.0 * alpha * 255
                                    result[ny, nx, 2] += color[2] / 255.0 * alpha * 255

        if atype == "dust":
            # Dust: darker specks
            num_dust = int(h * w * density * intensity * 0.005)
            for _ in range(min(num_dust, 100)):
                px = rng.randint(0, w)
                py = rng.randint(0, h)
                size = rng.randint(1, 2)
                alpha = rng.uniform(0.1, 0.4) * intensity
                for dy in range(-size, size + 1):
                    for dx in range(-size, size + 1):
                        if abs(dx) <= size and abs(dy) <= size:
                            ny, nx = py + dy, px + dx
                            if 0 <= ny < h and 0 <= nx < w:
                                result[ny, nx] *= (1.0 - alpha * 0.3)

        result = np.clip(result, 0, 255).astype(np.uint8)
        return result
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# LIGHT LEAKS
# ─────────────────────────────────────────────────────────────────────────────

def apply_light_leak(
    frame: np.ndarray,
    intensity: float = 0.1,
    ltype: str = "sweep",
    color: Optional[Tuple[int, int, int]] = None,
    time: float = 0.0,
    frequency: float = 0.3,
    seed: int = 42,
) -> Optional[np.ndarray]:
    """Add light leak overlay.

    Args:
        frame: uint8 RGB array (H, W, 3)
        intensity: 0.0-1.0
        ltype: sweep | corner | band | flare
        color: RGB tuple (None = warm)
        time: current time (for animation)
        frequency: how often leaks appear
        seed: random seed

    Returns:
        Modified frame or None on error.
    """
    try:
        if intensity <= 0.001:
            return frame.copy()

        if color is None:
            color = (255, 200, 150)  # warm default

        h, w = frame.shape[:2]
        rng = np.random.RandomState(seed + int(time * 50))

        result = frame.astype(np.float32)
        leak_color = np.array(color, dtype=np.float32)

        # Only apply leak occasionally based on frequency
        if rng.random() > frequency:
            return frame.copy()

        leak_mask = np.zeros((h, w), dtype=np.float32)

        if ltype == "sweep":
            # Diagonal sweep
            angle = rng.uniform(0, np.pi)
            offset = (rng.random() - 0.5) * w * 0.5
            for y in range(h):
                for x in range(w):
                    proj = x * np.cos(angle) + y * np.sin(angle) + offset
                    normalized = (proj / (w * 0.7)) % 1.0
                    if 0.3 < normalized < 0.7:
                        leak_mask[y, x] = (1.0 - abs(normalized - 0.5) * 4) * intensity

        elif ltype == "corner":
            # Corner leak
            corner = rng.randint(0, 4)
            cx, cy = w / 2, h / 2
            for y in range(h):
                for x in range(w):
                    if corner == 0:  # top-left
                        dx, dy = x, y
                    elif corner == 1:  # top-right
                        dx, dy = w - x, y
                    elif corner == 2:  # bottom-left
                        dx, dy = x, h - y
                    else:  # bottom-right
                        dx, dy = w - x, h - y
                    dist = np.sqrt(dx*dx + dy*dy) / np.sqrt(cx*cx + cy*cy)
                    if dist < 0.5:
                        leak_mask[y, x] = (1.0 - dist * 2) * intensity * 0.5

        elif ltype == "band":
            # Horizontal band
            band_y = rng.randint(int(h * 0.2), int(h * 0.8))
            band_h = rng.randint(int(h * 0.05), int(h * 0.15))
            for y in range(max(0, band_y - band_h), min(h, band_y + band_h)):
                alpha = (1.0 - abs(y - band_y) / band_h) * intensity * 0.4
                leak_mask[y, :] = alpha

        elif ltype == "flare":
            # Central flare
            cx, cy = w / 2, h / 2
            for y in range(h):
                for x in range(w):
                    dist = np.sqrt((x - cx)**2 + (y - cy)**2) / np.sqrt(cx*cx + cy*cy)
                    if dist < 0.6:
                        leak_mask[y, x] = (1.0 - dist) * intensity * 0.3

        # Apply leak
        leak_3d = np.dstack([leak_mask] * 3)
        result = result * (1.0 - leak_3d * 0.3) + leak_color.reshape(1, 1, 3) * leak_3d * 0.5

        result = np.clip(result, 0, 255).astype(np.uint8)
        return result
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# COLOR GRADE
# ─────────────────────────────────────────────────────────────────────────────

def apply_color_grade_legacy_v1(
    frame: np.ndarray,
    contrast: float = 1.05,
    saturation: float = 1.0,
    per_channel: Optional[Tuple[float, float, float]] = None,
    shadows: float = 1.0,
    highlights: float = 1.0,
    temperature: float = 0.0,
) -> Optional[np.ndarray]:
    """Apply color grade to frame.

    Args:
        frame: uint8 RGB array (H, W, 3)
        contrast: contrast multiplier (1.0 = no change)
        saturation: saturation multiplier
        per_channel: (R, G, B) multipliers
        shadows: shadow multiplier
        highlights: highlight multiplier
        temperature: -1.0 (cool/blue) to +1.0 (warm/orange)

    Returns:
        Modified frame or None on error.
    """
    try:
        if contrast == 1.0 and saturation == 1.0 and per_channel is None and temperature == 0.0:
            return frame.copy()

        result = frame.astype(np.float32)

        # Contrast
        if contrast != 1.0:
            mean = result.mean()
            result = (result - mean) * contrast + mean

        # Saturation
        if saturation != 1.0:
            gray = result.mean(axis=2, keepdims=True)
            result = gray + (result - gray) * saturation

        # Per-channel
        if per_channel is not None:
            result[:, :, 0] *= per_channel[0]
            result[:, :, 1] *= per_channel[1]
            result[:, :, 2] *= per_channel[2]

        # Shadows/highlights
        lum = result.mean(axis=2)
        shadow_mask = np.clip(1.0 - lum / 128.0, 0.0, 1.0)
        highlight_mask = np.clip((lum - 128.0) / 127.0, 0.0, 1.0)
        if shadows != 1.0:
            result *= (1.0 + (shadows - 1.0) * shadow_mask.reshape(h, w, 1))
        if highlights != 1.0:
            result *= (1.0 + (highlights - 1.0) * highlight_mask.reshape(h, w, 1))

        # Temperature
        if temperature != 0.0:
            if temperature > 0:
                # Warm: boost red, reduce blue
                result[:, :, 0] *= (1.0 + temperature * 0.1)
                result[:, :, 2] *= (1.0 - temperature * 0.08)
            else:
                # Cool: boost blue, reduce red
                result[:, :, 2] *= (1.0 + abs(temperature) * 0.1)
                result[:, :, 0] *= (1.0 - abs(temperature) * 0.08)

        result = np.clip(result, 0, 255).astype(np.uint8)
        return result
    except Exception:
        return None

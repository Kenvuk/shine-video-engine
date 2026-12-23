#!/usr/bin/env python3
"""
SHINE Cinematic Engine — Clip Composition Module
Modifies existing k.py to support video clips with landscape→9:16 composition.

DROP-IN UPGRADE for create_shine_video():
  - If `data` contains `clip_library` or `clips` → use video clips instead of BG images
  - Each clip gets intelligent 9:16 composition (smart crop / push-in / pan / cinematic bg)
  - Face detection via OpenCV Haar (no heavy AI models)
  - Works alongside existing image pipeline as fallback

Architecture:
  n8n / external caller
      ↓
  POST /create_video_ultra_premium
      ↓
  create_shine_video(data)  ← modified to accept clips
      ↓
  resolve_clips_or_images(data, cfg, tmp_dir)  ← NEW: picks clips or images
      ↓
  for each clip:
      compose_clip_9_16(clip_path, duration, cfg, seed, pack)  ← NEW
          ↓
          load clip → detect orientation → detect face → choose composition → render frames
      ↓
  CaptionRenderer + BrandRenderer + StarOutroRenderer (existing, reused)
  ↓
  Composite + write_videofile (existing, reused)
"""

import os
import sys
import math
import time
import random
import logging
import traceback
from typing import Tuple, List, Dict, Optional, Any
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageDraw, ImageFont
import subprocess
import json as _json
import json

try:
    import cv2
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False

logger = logging.getLogger("shine_cinematic")


# ═══════════════════════════════════════════════════════════════════════════════
# 9:16 COMPOSITION MODES
# ═══════════════════════════════════════════════════════════════════════════════

class CompositionMode:
    """
    Intelligent 9:16 landscape→portrait composition.

    MODES:
      A. SMART_CROP    — crop to 9:16, face-aware if face detected
      B. PUSH_IN       — start wider, slow push toward subject (cinematic dolly)
      C. PAN           — pan from edge → center (left/right bias)
      D. CINEMATIC_BG  — blurred enlarged background + centered original + grain
      E. EXTENDED      — cinematic bg + grain + vignette + bloom + halation

    Each clip gets a mode chosen by content analysis (face presence, aspect ratio, seed).
    """

    # Safe areas for 1080x1920 (keep captions away from UI overlays)
    SAFE_TOP = 180
    SAFE_BOTTOM = 300
    SAFE_LEFT = 70
    SAFE_RIGHT = 70

    # Available composition modes
    MODES = ["smart_crop", "push_in", "pan_left", "pan_right", "cinematic_bg", "extended"]
    
    # Probability weights per mode (tune after first render)
    MODE_WEIGHTS = {
        "smart_crop": 0.35,
        "push_in": 0.20,
        "pan_left": 0.10,
        "pan_right": 0.10,
        "cinematic_bg": 0.15,
        "extended": 0.10,
    }

    @staticmethod
    def choose_mode(has_face: bool, source_w: int, source_h: int, seed: int) -> str:
        """
        Choose the best composition mode for a clip.
        Considers face detection, aspect ratio, and randomness.
        """
        rng = random.Random(seed + source_w + source_h)
        # Portrait clips (source_h > source_w): use smart crop or extended
        if source_h > source_w * 1.1:
            modes = ["smart_crop", "extended", "push_in"]
            return rng.choice(modes)
        # Landscape clips (source_w > source_h * 1.1):
        elif source_w > source_h * 1.1:
            modes = ["cinematic_bg", "extended", "smart_crop"]
            weights = [0.4, 0.35, 0.25]
            return rng.choices(modes, weights=weights)[0]
        # Square-ish: prefer smart_crop
        else:
            return "smart_crop" if not has_face else "push_in"
    def __init__(
        self,
        clip_path: str,
        duration: float,
        cfg: Any,
        seed: int = 42,
        pack: str = "dark_luxury",
        target_w: int = 1080,
        target_h: int = 1920,
        fps: int = 24,
    ):
        self.clip_path = clip_path
        self.duration = min(duration, self._get_clip_duration())
        self.cfg = cfg
        self.seed = seed
        self.pack = get_pack(pack) if isinstance(pack, str) else pack
        self.target_w = target_w
        self.target_h = target_h
        self.fps = fps
        
        # Pre-analyze the clip
        self.source_w, self.source_h = self._get_dimensions()
        self.has_face = False
        self.faces = []
        self.subject_center = (self.source_w / 2, self.source_h / 2)
        self.composition_mode = "smart_crop"
        
        self._analyze()

    def _get_clip_duration(self) -> float:
        """Get clip duration via ffprobe."""
        try:
            result = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", self.clip_path],
                capture_output=True, text=True, timeout=10,
            )
            return float(result.stdout.strip())
        except Exception:
            return 5.0  # fallback

    def _get_dimensions(self) -> Tuple[int, int]:
        """Get video dimensions via ffprobe."""
        try:
            result = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height",
                 "-of", "csv=p=0:nk=1", self.clip_path],
                capture_output=True, text=True, timeout=10,
            )
            w, h = result.stdout.strip().split(",")
            return int(w), int(h)
        except Exception:
            return 1920, 1080  # fallback landscape

    def _analyze(self):
        """Pre-analyze clip: detect faces, choose composition mode."""
        # Read a middle frame for face detection
        try:
            import tempfile as _tmp_mod2
            _tmp2 = _tmp_mod2.NamedTemporaryFile(suffix=".png", delete=False)
            _tmp2_path = _tmp2.name
            _tmp2.close()
            result = subprocess.run(
                ["ffmpeg", "-y", "-i", self.clip_path,
                 "-ss", str(self.duration * 0.5),
                 "-frames:v", "1", "-update", "1", "-vframes", "1",
                 _tmp2_path, "-loglevel", "quiet"],
                capture_output=True, timeout=15,
            )
            if result.returncode == 0 and os.path.exists(_tmp2_path) and os.path.getsize(_tmp2_path) > 100:
                img = Image.open(_tmp2_path).convert("RGB")
                os.unlink(_tmp2_path)
                img_arr = np.array(img)
                self.faces = detect_faces(img_arr)
                self.has_face = len(self.faces) > 0
                self.subject_center = get_subject_center(img_arr, self.faces)
        except Exception as e:
            logger.debug(f"Clip analysis error for {self.clip_path}: {e}")
        
        # Choose composition mode
        self.composition_mode = CompositionMode.choose_mode(
            self.has_face, self.source_w, self.source_h, self.seed
        )
        
        logger.info(
            f"Clip compositor: {os.path.basename(self.clip_path)} "
            f"{self.source_w}x{self.source_h} | mode={self.composition_mode} "
            f"| face={self.has_face} | seed={self.seed}"
        )

    def render(self) -> Any:
        """
        Render the composed clip as a MoviePy VideoClip.
        Returns VideoClip(1080x1920, self.duration, self.fps).
        """
        from moviepy import VideoClip
        
        target_w, target_h = self.target_w, self.target_h
        fps = self.fps
        duration = self.duration
        
        # Pre-load base frame for composition calculations
        rng = random.Random(self.seed)
        
        # Use ffmpeg to extract frames on demand (more memory efficient)
        # We'll use a make_frame function that pipes from ffmpeg
        
        def make_frame(t: float) -> np.ndarray:
            """Generate a 9:16 frame at time t."""
            try:
                # Extract frame from source clip at time t (loops if beyond duration)
                frame = self._extract_frame(t)
                if frame is None:
                    # Ultimate fallback: return a very dark frame with subtle grain
                    # (should never happen with loop behavior, but safety net)
                    rng = random.Random(int(t * 1000) + self.seed)
                    dark = np.zeros((target_h, target_w, 3), dtype=np.uint8)
                    noise = rng.normal(0, 3, (target_h, target_w, 3)).astype(np.int16)
                    dark = np.clip(dark.astype(np.int16) + noise, 0, 255).astype(np.uint8)
                    return dark
                
                # Compose to 9:16
                composed = self._compose_frame(frame, t)
                return composed
            except Exception as e:
                logger.debug(f"Frame error @ t={t:.2f}: {e}")
                # Return dark frame with grain as ultimate fallback
                rng = random.Random(int(t * 1000) + self.seed)
                dark = np.zeros((target_h, target_w, 3), dtype=np.uint8)
                noise = rng.normal(0, 3, (target_h, target_w, 3)).astype(np.int16)
                return np.clip(dark.astype(np.int16) + noise, 0, 255).astype(np.uint8)
        
        clip = VideoClip(make_frame, duration=duration).with_fps(fps)
        
        # Try to extract audio from source clip (mute by default — SHINE narration is dominant)
        # Audio is intentionally NOT carried over from source clips per spec §34
        # If audio is desired, it would be mixed separately
        
        return clip

    def _extract_frame(self, t: float) -> Optional[np.ndarray]:
        """Extract a single frame from the source clip at time t.
        When t exceeds clip duration, loops back to (t % clip_dur)
        or freezes on the last frame for a cinematic hold."""
        try:
            clip_dur = self._get_clip_duration()
            # Loop: wrap t back into clip duration
            looped_t = t % max(clip_dur, 0.1)
            import tempfile as _tmp_mod
            _tmp = _tmp_mod.NamedTemporaryFile(suffix=".png", delete=False)
            _tmp_path = _tmp.name
            _tmp.close()
            result = subprocess.run(
                ["ffmpeg", "-y", "-ss", str(looped_t), "-i", self.clip_path,
                 "-frames:v", "1", "-update", "1", "-vframes", "1",
                 _tmp_path, "-loglevel", "quiet"],
                capture_output=True, timeout=10,
            )
            if result.returncode == 0 and os.path.exists(_tmp_path) and os.path.getsize(_tmp_path) > 100:
                img = Image.open(_tmp_path).convert("RGB")
                frame = np.array(img)
                os.unlink(_tmp_path)
                return frame
            if os.path.exists(_tmp_path):
                os.unlink(_tmp_path)
        except Exception as e:
            logger.debug(f"Frame extraction error @ t={t:.2f}: {e}")
        return None

    def _compose_frame(self, frame: np.ndarray, t: float) -> np.ndarray:
        """
        Compose a source frame into 9:16 target.
        Dispatches to the chosen composition mode.
        """
        mode = self.composition_mode
        source_h, source_w = frame.shape[:2]
        
        if mode == "smart_crop":
            return self._compose_smart_crop(frame, t)
        elif mode == "push_in":
            return self._compose_push_in(frame, t)
        elif mode in ("pan_left", "pan_right"):
            return self._compose_pan(frame, t, mode)
        elif mode == "cinematic_bg":
            return self._compose_cinematic_bg(frame, t)
        elif mode == "extended":
            return self._compose_extended(frame, t)
        else:
            return self._compose_smart_crop(frame, t)  # fallback

    def _compose_smart_crop(self, frame: np.ndarray, t: float) -> np.ndarray:
        """
        MODE A — SMART CROP
        
        Crop the landscape frame to 9:16, centered on subject/face.
        If face detected, crop moves toward face. Smooth movement.
        """
        target_w, target_h = self.target_w, self.target_h
        source_h, source_w = frame.shape[:2]
        
        # Calculate crop dimensions (9:16 from source)
        crop_aspect = target_w / target_h  # 1080/1920 = 0.5625
        
        # Source aspect
        source_aspect = source_w / source_h
        
        if source_aspect > crop_aspect:
            # Source is wider than 9:16 — crop horizontally
            crop_w = int(source_h * crop_aspect)
            crop_h = source_h
        else:
            # Source is taller — crop vertically (rare for landscape)
            crop_w = source_w
            crop_h = int(source_w / crop_aspect)
        
        # Determine crop position based on subject
        subject_x, subject_y = self.subject_center
        
        # Add subtle animated drift (gentle, not random jumps)
        drift_x = int(20 * math.sin(t * 0.5 + self.seed))
        drift_y = int(10 * math.cos(t * 0.3 + self.seed * 0.7))
        
        # Center crop on subject
        center_x = min(max(subject_x + drift_x, crop_w // 2), source_w - crop_w // 2)
        center_y = min(max(subject_y + drift_y, crop_h // 2), source_h - crop_h // 2)
        
        x0 = int(center_x - crop_w // 2)
        y0 = int(center_y - crop_h // 2)
        
        # Clamp to source bounds
        x0 = max(0, min(x0, source_w - crop_w))
        y0 = max(0, min(y0, source_h - crop_h))
        
        cropped = frame[y0:y0 + crop_h, x0:x0 + crop_w]
        
        # Resize to target (1080x1920)
        result = np.array(
            Image.fromarray(cropped).resize((target_w, target_h), Image.LANCZOS)
        )
        
        return result

    def _compose_push_in(self, frame: np.ndarray, t: float) -> np.ndarray:
        """
        MODE B — CINEMATIC PUSH-IN
        
        Start with a slightly wider crop and slowly push toward the subject.
        1.00x → 1.02x → 1.04x → 1.06x over duration.
        """
        target_w, target_h = self.target_w, self.target_h
        source_h, source_w = frame.shape[:2]
        crop_aspect = target_w / target_h
        
        # Push factor: starts at 1.0, ends at ~1.06
        push_factor = 1.0 + 0.06 * (t / self.duration)
        
        # Base crop size (wider at start)
        crop_h = int(source_h / push_factor)
        crop_w = int(crop_h * crop_aspect)
        
        # Clamp
        crop_h = min(crop_h, source_h)
        crop_w = min(crop_w, source_w)
        
        # Subject-centered position
        subject_x, subject_y = self.subject_center
        
        # Drift (subtle)
        drift_x = int(15 * math.sin(t * 0.4 + self.seed))
        drift_y = int(8 * math.cos(t * 0.25 + self.seed * 0.5))
        
        center_x = min(max(subject_x + drift_x, crop_w // 2), source_w - crop_w // 2)
        center_y = min(max(subject_y + drift_y, crop_h // 2), source_h - crop_h // 2)
        
        x0 = int(center_x - crop_w // 2)
        y0 = int(center_y - crop_h // 2)
        x0 = max(0, min(x0, source_w - crop_w))
        y0 = max(0, min(y0, source_h - crop_h))
        
        cropped = frame[y0:y0 + crop_h, x0:x0 + crop_w]
        result = np.array(
            Image.fromarray(cropped).resize((target_w, target_h), Image.LANCZOS)
        )
        
        return result

    def _compose_pan(self, frame: np.ndarray, t: float, mode: str) -> np.ndarray:
        """
        MODE C — PAN
        
        Pan from one side toward center.
        pan_left: start with subject on left, pan right toward center
        pan_right: start with subject on right, pan left toward center
        """
        target_w, target_h = self.target_w, self.target_h
        source_h, source_w = frame.shape[:2]
        crop_aspect = target_w / target_h
        
        crop_w = int(source_h * crop_aspect)
        crop_h = source_h
        
        # Pan progress: 0 → 1 over duration
        progress = t / self.duration
        
        # Subject position bias
        subject_x, subject_y = self.subject_center
        
        # For pan_left: start further left, move toward center
        # For pan_right: start further right, move toward center
        if mode == "pan_left":
            start_bias = -crop_w * 0.3  # start 30% left of subject
            end_bias = 0  # end at subject
        else:  # pan_right
            start_bias = crop_w * 0.3  # start 30% right of subject
            end_bias = 0  # end at subject
        
        bias = start_bias + (end_bias - start_bias) * progress
        
        center_x = subject_x + bias + int(10 * math.sin(t * 0.3))
        center_y = subject_y + int(5 * math.cos(t * 0.2))
        
        center_x = min(max(center_x, crop_w // 2), source_w - crop_w // 2)
        center_y = min(max(center_y, crop_h // 2), source_h - crop_h // 2)
        
        x0 = int(center_x - crop_w // 2)
        y0 = int(center_y - crop_h // 2)
        x0 = max(0, min(x0, source_w - crop_w))
        y0 = max(0, min(y0, source_h - crop_h))
        
        cropped = frame[y0:y0 + crop_h, x0:x0 + crop_w]
        result = np.array(
            Image.fromarray(cropped).resize((target_w, target_h), Image.LANCZOS)
        )
        
        return result

    def _compose_cinematic_bg(self, frame: np.ndarray, t: float) -> np.ndarray:
        """
        MODE D — CINEMATIC BACKGROUND
        
        Blurred enlarged version as background +
        original landscape clip centered +
        subtle darkening +
        grain
        
        ┌─────────────────────────┐
        │  blurred background     │
        │                         │
        │   ┌───────────────┐     │
        │   │ original clip │     │
        │   │  landscape    │     │
        │   └───────────────┘     │
        │                         │
        └─────────────────────────┘
        """
        target_w, target_h = self.target_w, self.target_h
        source_h, source_w = frame.shape[:2]
        
        # Create blurred enlarged background
        bg = Image.fromarray(frame)
        # Scale to fill target (cover)
        scale = max(target_w / source_w, target_h / source_h) * 1.1
        bg_w = int(source_w * scale)
        bg_h = int(source_h * scale)
        bg = bg.resize((bg_w, bg_h), Image.LANCZOS)
        # Center crop to target
        bx0 = (bg_w - target_w) // 2
        by0 = (bg_h - target_h) // 2
        bg = bg.crop((bx0, by0, bx0 + target_w, by0 + target_h))
        # Heavy blur
        bg = bg.filter(ImageFilter.GaussianBlur(radius=25))
        # Subtle darkening
        bg_enhancer = ImageEnhance.Brightness(bg)
        bg = bg_enhancer.enhance(0.7)
        bg_arr = np.array(bg).astype(np.float32)
        
        # Original landscape clip centered
        # Calculate scaled size to fit within target while maintaining aspect
        scale = min(target_w / source_w, target_h / source_h)
        clip_w = int(source_w * scale)
        clip_h = int(source_h * scale)
        
        # Add subtle animated drift
        drift_x = int(15 * math.sin(t * 0.3 + self.seed))
        drift_y = int(8 * math.cos(t * 0.2 + self.seed * 0.7))
        
        # Center the clip
        clip_x = (target_w - clip_w) // 2 + drift_x
        clip_y = (target_h - clip_h) // 2 + drift_y
        
        # Clip border (subtle dark frame)
        clip_x = max(0, min(clip_x, target_w - clip_w))
        clip_y = max(0, min(clip_y, target_h - clip_h))
        
        # Resize original to fit
        clip_img = Image.fromarray(frame).resize((clip_w, clip_h), Image.LANCZOS)
        clip_arr = np.array(clip_img).astype(np.float32)
        
        # Composite: place original over blurred background
        result = bg_arr.copy()
        y0, y1 = clip_y, clip_y + clip_h
        x0, x1 = clip_x, clip_x + clip_w
        
        # Subtle vignette darkening at edges of the clip area
        result[y0:y1, x0:x1] = clip_arr
        
        # Add grain
        rng = np.random.RandomState(int(t * 1000 + self.seed))
        grain = rng.standard_normal((target_h, target_w, 3)).astype(np.float32) * 0.03
        result = result + grain
        
        result = np.clip(result, 0, 255).astype(np.uint8)
        
        return result

    def _compose_extended(self, frame: np.ndarray, t: float) -> np.ndarray:
        """
        MODE E — EXTENDED CINEMATIC FRAME
        
        Same as cinematic_bg but with:
        - grain
        - vignette
        - subtle bloom
        - halation
        - color grade
        """
        target_w, target_h = self.target_w, self.target_h
        source_h, source_w = frame.shape[:2]
        
        # Start with cinematic_bg composition
        result = self._compose_cinematic_bg(frame, t).astype(np.float32)
        
        # --- VIGNETTE ---
        Y, X = np.ogrid[:target_h, :target_w]
        cx, cy = target_w / 2, target_h / 2
        dist = np.sqrt((X - cx)**2 + (Y - cy)**2) / (np.sqrt(cx**2 + cy**2))
        vignette = np.clip(1.0 - dist * 0.4, 0.0, 1.0)  # 40% darkening at corners
        result = result * vignette[..., np.newaxis]
        
        # --- SUBTLE BLOOM on bright areas ---
        # Extract bright pixels, blur them, add back
        bright_mask = np.mean(result, axis=2) > 180  # bright areas
        if bright_mask.any():
            bright = result.copy()
            bright[~bright_mask] = 0
            bright_img = Image.fromarray(np.clip(bright, 0, 255).astype(np.uint8))
            bloom = bright_img.filter(ImageFilter.GaussianBlur(radius=8))
            bloom_arr = np.array(bloom).astype(np.float32) * 0.15  # subtle
            result = result + bloom_arr
        
        # --- HALATION (warm glow around highlights) ---
        warm_glow = np.array([1.0, 0.85, 0.5], dtype=np.float32)  # warm gold
        highlight_intensity = np.clip((np.mean(result, axis=2) - 200) / 55, 0, 1)
        result = result + highlight_intensity[..., np.newaxis] * warm_glow * 0.08
        
        # --- SUBTLE COLOR GRADE (warm highlights, cool shadows) ---
        luminance = np.mean(result, axis=2)
        shadow_mask = luminance < 80
        highlight_mask = luminance > 180
        result[shadow_mask] = result[shadow_mask] * np.array([0.9, 0.95, 1.05])  # cool shadows
        result[highlight_mask] = result[highlight_mask] * np.array([1.05, 1.0, 0.95])  # warm highlights
        
        # --- GRAIN (additional) ---
        rng = np.random.RandomState(int(t * 1000 + self.seed + 1))
        grain = rng.standard_normal((target_h, target_w, 3)).astype(np.float32) * 0.02
        result = result + grain
        
        result = np.clip(result, 0, 255).astype(np.uint8)
        
        return result


# ═══════════════════════════════════════════════════════════════════════════════
# CLIP SELECTION
# ═══════════════════════════════════════════════════════════════════════════════

def select_clips(
    clip_library_path: str,
    num_clips: int,
    duration: float,
    seed: int,
    narration_text: str = "",
    pack: str = "dark_luxury",
) -> List[Dict]:
    """Select clips with brightness-aware, pack-specific filtering."""
    library = Path(clip_library_path)
    manifest_path = library / "manifest.json"
    clips = []
    manifest_valid = False
    if manifest_path.exists():
        with open(manifest_path) as f:
            manifest = _json.load(f)
        if isinstance(manifest, list):
            existing = 0
            for entry in manifest:
                fpath = entry.get("file", "")
                if os.path.exists(os.path.join(clip_library_path, fpath)):
                    existing += 1
            if existing >= max(1, len(manifest) // 2):
                manifest_valid = True
                clips = manifest
            else:
                logger.warning(
                    f"manifest.json has {len(manifest)} entries but only "
                    f"{existing} exist on disk. Falling back to directory scan."
                )
        elif isinstance(manifest, dict) and "clips" in manifest:
            existing = 0
            for entry in manifest["clips"]:
                fpath = entry.get("file", "")
                if os.path.exists(os.path.join(clip_library_path, fpath)):
                    existing += 1
            if existing >= max(1, len(manifest["clips"]) // 2):
                manifest_valid = True
                clips = manifest["clips"]
            else:
                logger.warning(
                    f"manifest.json has {len(manifest['clips'])} entries but only "
                    f"{existing} exist on disk. Falling back to directory scan."
                )

    if not manifest_valid:
        for fp in sorted(library.glob("*.mp4")):
            clips.append({"path": str(fp), "id": str(fp), "duration": 2.0, "source": fp.stem, "width": 1920, "height": 1080})
    if not clips:
        logger.warning(f"No clips found in {clip_library_path}")
        return []
    for c in clips:
        if "path" not in c and "file" in c:
            c["path"] = str(library / c["file"])
        if "duration" not in c and "duration_sec" in c:
            c["duration"] = c["duration_sec"]
        if "width" not in c and "resolution" in c:
            res = c["resolution"]
            if isinstance(res, list) and len(res) >= 2:
                c["width"], c["height"] = res[0], res[1]
            elif isinstance(res, dict):
                c["width"] = res.get("width", 1920)
                c["height"] = res.get("height", 1080)
        if "source" not in c:
            c["source"] = os.path.basename(c.get("path", "")).rsplit(".", 1)[0]
        if "brightness" not in c:
            bc = {"brightness_very_dark": 0.07, "brightness_dark": 0.20, "brightness_medium": 0.40,
                  "brightness_bright": 0.60, "brightness_very_bright": 0.80}
            for tag in c.get("tags", []):
                if tag in bc:
                    c["brightness"] = bc[tag]
                    break
            if "brightness" not in c:
                c["brightness"] = 0.5
        c["brightness"] = c.get("brightness")
        if c["brightness"] is None:
            c["brightness"] = 0.5
    # Usable clips: long enough AND not near-black. The manifest now carries
    # MEASURED brightness, so near-black footage (< 0.10) is excluded instead
    # of being randomly picked - that is what produced black-looking segments.
    available = [c for c in clips
                 if c.get("duration", 2.0) >= 0.3
                 and (c.get("brightness") is None or c.get("brightness") >= 0.10)]
    if not available:
        available = clips
    _excluded = len(clips) - len(available)
    if _excluded:
        logger.info(f"Brightness floor: excluded {_excluded} clips (near-black or too short)")
    # ── ANTI-REPETITION (Phase 3C) ────────────────────────────────────────
    # render_history.json already existed and recorded 50 renders, but nothing
    # ever READ it, so successive renders happily reused the same clips. Load
    # the filenames used by the last few renders and prefer fresh clips.
    recent = set()
    previous = []
    try:
        _hist = load_render_history()
        _renders = _hist.get("renders", [])
        if _renders:
            previous = [os.path.basename(x) for x in (_renders[-1].get("clips") or [])]
            for _r in _renders[-RECENT_RENDER_WINDOW:]:
                for _c in (_r.get("clips") or []):
                    recent.add(os.path.basename(_c))
    except Exception as _e:
        logger.debug(f"render history unavailable: {_e}")

    rng = random.Random(seed)
    # CANDIDATE B: prefer clips that can FILL a whole segment, so the renderer
    # never has to hold/loop. Clips shorter than the segment stay eligible but
    # are only drawn once the long pool is used up (a stable partition keeps
    # them last rather than excluding them).
    # select_clips() receives no cfg, so use the production segment constant
    # (cfg.clip_segment_seconds defaults to 2.5 in k.py).
    _seg_len = float(SEGMENT_SECONDS_DEFAULT)
    _long = [c for c in available if (c.get("duration") or 0) >= _seg_len]
    _short = [c for c in available if (c.get("duration") or 0) < _seg_len]
    if _long:
        available = _long + _short
        logger.info(f"Segment-fill preference: {len(_long)} clips >= {_seg_len}s "
                    f"preferred, {len(_short)} shorter kept as fallback")
    # Shuffle the enumeration order so the pick is not biased toward manifest
    # order (random.choices walks a cumulative-weight list front to back).
    # NOTE (Candidate B): do NOT shuffle across the long/short boundary --
    # that would let a short clip be drawn while long ones remain. Shuffle each
    # tier independently instead.
    if '_long' in dir() and _long:
        rng.shuffle(_long)
        rng.shuffle(_short)
        available = _long + _short
    else:
        available = list(available)
        rng.shuffle(available)
    bp = "balanced"
    if pack == "dark_luxury": bp = "dark"
    elif pack in ("minimal", "emotional"): bp = "subdued"
    elif pack in ("energy", "velocity", "glitch"): bp = "bright"
    elif pack in ("dream", "halation", "analog"): bp = "mixed"
    def b_tier(c):
        b = c.get("brightness", 0.5)
        return ("very_dark" if b < 0.20 else "dark" if b < 0.314 else "medium" if b < 0.47 else "bright" if b < 0.67 else "very_bright")
    if bp == "dark": pp = ["very_dark","dark","medium","bright","very_bright"]
    elif bp == "subdued": pp = ["dark","very_dark","medium","bright","very_bright"]
    elif bp == "balanced": pp = ["medium","dark","bright","very_dark","very_bright"]
    elif bp == "bright": pp = ["bright","very_bright","medium","dark","very_dark"]
    elif bp == "mixed": pp = ["medium","bright","dark","very_dark","very_bright"]
    else: pp = ["medium","dark","bright","very_dark","very_bright"]
    sc = {}
    for c in available:
        s = c.get("source","unknown"); sc[s] = sc.get(s,0)+1
    ss = sorted(sc.items(), key=lambda x: -x[1])
    selected = []; used_s = set(); used_ids = set()
    def pw(pool, is_dark):
        if is_dark:
            tw = {"very_dark":5.0,"dark":4.0,"medium":2.0,"bright":1.0,"very_bright":0.5}
            w = [tw.get(b_tier(c),1.0) for c in pool]
            return rng.choices(pool, weights=w, k=1)[0]
        return rng.choice(pool)
    for i in range(min(num_clips, len(available))):
        is_dark = (bp == "dark")
        # Anti-repetition: prefer clips NOT in the last few renders. Only fall
        # back to recently-used clips once every fresh clip is exhausted.
        def _fresh(pool_c):
            _f = [c for c in pool_c if c["id"] not in used_ids
                  and os.path.basename(c.get("path", "")) not in recent]
            if _f:
                return _f
            return [c for c in pool_c if c["id"] not in used_ids]
        if is_dark:
            # Candidate B: draw only from the segment-filling tier while it has
            # clips left; short clips are a fallback, not part of the main draw.
            _pool = _long if _long else available
            _rest = _fresh(_pool)
            if not _rest:
                _rest = _fresh(available)
            if not _rest:
                break
            _tw = {"very_dark":5.0,"dark":4.0,"medium":2.0,"bright":1.0,"very_bright":0.5}
            _w = [_tw.get(b_tier(c),1.0) for c in _rest]
            clip = rng.choices(_rest, weights=_w, k=1)[0]
        else:
            # NOTE (Phase 3C): this used to route clip #1 to a fixed handful of
            # sources (ss[1:3] / ss[-2:]) and 70% of later picks into already
            # used sources, which concentrated every render onto the same few
            # anime series. Now the pool is the whole fresh remaining set; the
            # source grouping only nudges the BRIGHTNESS tier preference.
            # Candidate B: prefer the segment-filling tier (see above).
            sp = _fresh(_long if _long else available)
            if not sp:
                sp = _fresh(available)
            if not sp:
                break
            pool = None
            for tn in pp:
                tc = [c for c in sp if b_tier(c)==tn]
                if tc: pool = tc; break
            if not pool: pool = sp
            if not pool: break
            clip = pw(pool, is_dark)
        selected.append(clip); used_ids.add(clip["id"]); used_s.add(clip.get("source",""))
        if _long and clip.get("id") in {c.get("id") for c in _long}:
            _long = [c for c in _long if c.get("id") != clip.get("id")]
    logger.info(f"Selected {len(selected)} clips from {len(available)} available (pool={bp}, sources={len(used_s)})")
    # ── DIAGNOSTICS (Phase 3C, requirement 7) ─────────────────────────────
    if previous:
        _prev = set(previous)
        _sel = [os.path.basename(c.get("path", "")) for c in selected]
        _ov = len([x for x in _sel if x in _prev])
        logger.info(
            f"[CLIPSELECT] seed={seed} discovered={len(clips)} eligible={len(available)} "
            f"selected={len(selected)} fresh_pool={len(available) - len([c for c in available if os.path.basename(c.get('path','')) in recent])} "
            f"recent_window={RECENT_RENDER_WINDOW} overlap_with_previous={_ov}"
        )
    else:
        logger.info(
            f"[CLIPSELECT] seed={seed} discovered={len(clips)} eligible={len(available)} "
            f"selected={len(selected)} (no previous render in history)"
        )
    for _i, _c in enumerate(selected[:20]):
        logger.info(f"[CLIPSELECT]   {_i+1:02d}. {os.path.basename(_c.get('path',''))}")
    return selected


def mix_audio(
    voice_clip: Any,
    music_dir: str,
    total_duration: float,
    cfg: Any,
    seed: int,
    add_sfx: bool = True,
) -> Any:
    """
    Mix voice + music + optional SFX.
    
    Music ducks underneath narration automatically.
    SFX applied with probability (not on every clip).
    """
    from moviepy import (
        AudioFileClip, CompositeAudioClip, concatenate_audioclips,
        AudioFadeIn, AudioFadeOut,
    )
    from moviepy.audio.fx.MultiplyVolume import MultiplyVolume as volumex
    
    music_clip = None
    
    # Music
    if os.path.exists(music_dir):
        music_files = [
            os.path.join(music_dir, f)
            for f in os.listdir(music_dir)
            if f.lower().endswith((".mp3", ".wav", ".ogg", ".flac"))
        ]
        if music_files:
            rng = random.Random(seed)
            mf = rng.choice(music_files)
            try:
                raw_music = AudioFileClip(mf)
                if raw_music.duration < total_duration:
                    loops = math.ceil(total_duration / raw_music.duration)
                    raw_music = concatenate_audioclips([raw_music] * loops)
                music_clip = raw_music.subclipped(0, total_duration)
                # Duck music under voice: music volume lower
                music_vol = getattr(cfg, "music_volume_boost", 0.092) * 0.8
                music_clip = music_clip.with_effects([
                    volumex(music_vol),
                    AudioFadeIn(1.5),
                    AudioFadeOut(1.5),
                ])
            except Exception as e:
                logger.warning(f"Music load failed: {e}")
    
    # Build audio composite
    audio_layers = [voice_clip]
    if music_clip:
        audio_layers.append(music_clip)
    
    final_audio = CompositeAudioClip(audio_layers)
    
    return final_audio


# ═══════════════════════════════════════════════════════════════════════════════
# RENDER HISTORY (anti-repetition)
# ═══════════════════════════════════════════════════════════════════════════════

RENDER_HISTORY_PATH = "/app/shine_data/render_history.json"
# How many previous renders count as "recent" for anti-repetition.
RECENT_RENDER_WINDOW = 5
# Production clip segment length (k.py: cfg.clip_segment_seconds = 2.5).
SEGMENT_SECONDS_DEFAULT = 2.5


def load_render_history() -> Dict:
    """Load render history for anti-repetition."""
    if os.path.exists(RENDER_HISTORY_PATH):
        try:
            with open(RENDER_HISTORY_PATH) as f:
                return _json.load(f)
        except Exception:
            pass
    return {"renders": [], "last_seed": 0}


def save_render_history(history: Dict):
    """Save render history."""
    try:
        os.makedirs(os.path.dirname(RENDER_HISTORY_PATH), exist_ok=True)
        with open(RENDER_HISTORY_PATH, "w") as f:
            _json.dump(history, f, indent=2)
    except Exception as e:
        logger.debug(f"Could not save render history: {e}")


def record_render(history: Dict, seed: int, pack: str, clips: List[Dict], music: str):
    """Record a render in history."""
    history["renders"].append({
        "seed": seed,
        "pack": pack,
        "clips": [os.path.basename(c.get("path", "")) for c in clips],
        "music": os.path.basename(music) if music else None,
        "timestamp": time.time(),
    })
    # Keep only last 50 renders
    history["renders"] = history["renders"][-50:]
    history["last_seed"] = seed
    save_render_history(history)


# ═══════════════════════════════════════════════════════════════════════════════
# QUALITY CONTROL
# ═══════════════════════════════════════════════════════════════════════════════

def qc_video(output_path: str) -> Dict:
    """
    Quality control check on final video.
    Returns dict with checks and pass/fail status.
    """
    result = {
        "passed": True,
        "checks": {},
        "errors": [],
    }
    
    if not os.path.exists(output_path):
        result["passed"] = False
        result["errors"].append("File does not exist")
        return result
    
    file_size = os.path.getsize(output_path)
    result["checks"]["file_size"] = file_size
    if file_size < 10000:
        result["passed"] = False
        result["errors"].append(f"File too small: {file_size} bytes")
    
    # Probe with ffprobe
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", 
             "stream=codec_type,width,height,r_frame_rate,duration",
             "-of", "json", output_path],
            capture_output=True, text=True, timeout=10,
        )
        if probe.returncode == 0:
            info = _json.loads(probe.stdout)
            streams = info.get("streams", [])
            
            video_streams = [s for s in streams if s.get("codec_type") == "video"]
            audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
            
            if video_streams:
                vs = video_streams[0]
                w = int(vs.get("width", 0))
                h = int(vs.get("height", 0))
                result["checks"]["resolution"] = f"{w}x{h}"
                if w != cfg.width or h != cfg.height:
                    result["errors"].append(f"Wrong resolution: {w}x{h}, expected {cfg.width}x{cfg.height}")
                    result["passed"] = False
                result["checks"]["fps"] = vs.get("r_frame_rate", "?")
            
            if audio_streams:
                result["checks"]["has_audio"] = True
            else:
                result["checks"]["has_audio"] = False
                result["errors"].append("No audio stream")
                result["passed"] = False
            
            for s in streams:
                dur = s.get("duration", "?")
                if dur != "?":
                    result["checks"]["duration"] = f"{float(dur):.2f}s"
    except Exception as e:
        result["errors"].append(f"ffprobe error: {e}")
    
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN COMPOSITION ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════


class ClipCompositor:
    """Per-clip 9:16 composition engine."""
    def __init__(self, clip_path, duration, cfg, seed=42, pack="dark_luxury",
                 target_w=1080, target_h=1920, fps=24):
        self.clip_path = clip_path
        self.duration = duration
        self.cfg = cfg
        self.seed = seed
        self.pack_name = pack
        self.target_w = target_w
        self.target_h = target_h
        self.fps = fps
        self.has_face = False
        self.face_box = None
        self.composition_mode = "smart_crop"
        self.source_duration = None   # real duration of source (set in probe below)
        self.pack = get_pack(pack) if isinstance(pack, str) else pack
        # PHASE 1: one deterministic motion plan per clip (see build_motion_plan).
        self.motion_plan = build_motion_plan(
            self.pack, seed, float(getattr(cfg, "effect_boost", 1.6) or 1.0))
        self.rng = random.Random(seed)
        if CV2_AVAILABLE:
            try:
                cap = cv2.VideoCapture(clip_path)
                ret, frame = cap.read()
                cap.release()
                if ret:
                    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    faces = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml").detectMultiScale(gray, 1.1, 4)
                    self.has_face = len(faces) > 0
                    if self.has_face:
                        self.face_box = faces[0]
            except Exception:
                pass
        try:
            import ffmpeg
            probe = ffmpeg.probe(clip_path)
            try:
                _dur = (probe.get("format") or {}).get("duration") \
                       or (probe["streams"][0].get("duration"))
                if _dur:
                    self.source_duration = float(_dur)
            except Exception:
                pass
            w, h = int(probe["streams"][0]["width"]), int(probe["streams"][0]["height"])
            aspect = w / max(h, 1)
            # Phase 4: pick the composition mode against the TARGET aspect, not
            # a hard-coded 9:16. On a 16:9 canvas a 16:9 source fills the frame
            # via smart_crop (no crop when the aspects match); only sources
            # NARROWER than the target use letterbox + blurred background.
            target_aspect = target_w / max(target_h, 1)
            if aspect < target_aspect - 0.15:
                self.composition_mode = "cinematic_bg"
            else:
                self.composition_mode = "smart_crop"
        except Exception:
            pass

    def _probe_source_duration(self) -> float:
        """BLACKFIX2: reliable source duration (ffprobe fallback)."""
        try:
            r = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", self.clip_path],
                capture_output=True, text=True, timeout=10)
            if r.returncode == 0 and r.stdout.strip():
                self.source_duration = float(r.stdout.strip())
        except Exception:
            pass
        return self.source_duration

    def render(self, frame_mode=None, frame_style=None, start_time=0.0):
        from moviepy import VideoClip, CompositeVideoClip
        import numpy as np
        import io
        from PIL import Image

        target_w, target_h = self.target_w, self.target_h

        # ── Frame selection (CRT V1) ─────────────────────────────────────
        # `frame_style` (an already-resolved concrete style) wins over
        # `frame_mode` (a mode to resolve here). Anything unrecognised RAISES:
        # an explicit frame request must never silently render frameless.
        _frame_renderer = None
        _wanted = (frame_style or frame_mode or "").strip().lower()
        if _wanted:
            if _wanted in ("crt", "crt_a", "crt_b", "crt_c"):
                from shine.cinematic_engine.crt_screen import render_crt
                _variant = _wanted[4:] if len(_wanted) > 3 else "a"
                _frame_style = f"crt_{_variant}"
                _frame_renderer = (lambda im, w, h, _v=_variant:
                                   render_crt(im, w, h, _v))
            elif _wanted == "polaroid":
                from shine.cinematic_engine.polaroid_frames import (
                    pick_frame_style, FRAME_RENDERERS)
                _frame_style = pick_frame_style(self.rng, self.seed)
                _frame_renderer = FRAME_RENDERERS[_frame_style]
            else:
                from shine.cinematic_engine.polaroid_frames import FRAME_RENDERERS
                if _wanted in FRAME_RENDERERS:
                    _frame_style = _wanted
                    _frame_renderer = FRAME_RENDERERS[_wanted]
                else:
                    _known = ("polaroid", "crt", "crt_a", "crt_b", "crt_c") \
                             + tuple(FRAME_RENDERERS.keys())
                    raise ValueError(
                        f"unsupported frame mode {frame_style or frame_mode!r}; "
                        f"expected one of {_known}")
            # Log choice
            import logging
            logging.info(f"Frame style: {_frame_style} "
                         f"(requested={frame_style or frame_mode!r}, seed={self.seed})")

        def make_frame(t):
            # Bounds check on RELATIVE time t (with_start passes t - start)
            if t < 0 or t >= self.duration:
                return np.zeros((self.target_h, self.target_w, 3), dtype=np.uint8)
            try:
                import subprocess as sp
                import tempfile as _tmp_mod3
                _tmp3 = _tmp_mod3.NamedTemporaryFile(suffix=".png", delete=False)
                _tmp3_path = _tmp3.name
                _tmp3.close()
                # Seek to the right position in the source clip.
                # Never seek past the real source end - hold the last frame
                # instead (prevents black frames when a clip is shorter than
                # its assigned timeline segment).
                # BLACKFIX2: HOLD the last frame instead of clamping (which
                # fell through to black) or looping (which showed a hard cut).
                # A hold is continuous AND never black, and matches the
                # "cinematic hold" behaviour documented on _extract_frame.
                _src_dur = self.source_duration or self._probe_source_duration()
                if _src_dur and _src_dur > 0.2:
                    # margin kept well inside the source so extraction succeeds
                    _hold_t = max(_src_dur - max(0.15, _src_dur * 0.06), 0.0)
                    _effective_t = t if t < _hold_t else _hold_t
                else:
                    _effective_t = min(t, max(self.duration - 0.01, 0.0))
                result = sp.run(
                    ["ffmpeg", "-y", "-ss", str(_effective_t),
                     "-i", self.clip_path,
                     "-frames:v", "1", "-update", "1", "-vframes", "1",
                     _tmp3_path, "-loglevel", "quiet"],
                    capture_output=True, timeout=10)
                if result.returncode == 0 and os.path.exists(_tmp3_path) and os.path.getsize(_tmp3_path) > 100:
                    img = Image.open(_tmp3_path)
                    src = np.array(img)
                    os.unlink(_tmp3_path)
                    if len(src.shape) == 2:
                        src = np.stack([src]*3, axis=-1)
                    elif src.shape[2] == 4:
                        src = src[:, :, :3]
                else:
                    try:
                        _rt = min(max((self.source_duration or 1.0) * 0.5, 0.05),
                                  max(self.duration - 0.01, 0.05))
                        r2 = sp.run(
                            ["ffmpeg", "-y", "-ss", str(_rt), "-i", self.clip_path,
                             "-frames:v", "1", "-update", "1", "-vframes", "1",
                             _tmp3_path, "-loglevel", "quiet"],
                            capture_output=True, timeout=10)
                        if r2.returncode == 0 and os.path.exists(_tmp3_path) and os.path.getsize(_tmp3_path) > 100:
                            img = Image.open(_tmp3_path)
                            src = np.array(img)
                            os.unlink(_tmp3_path)
                            if len(src.shape) == 2:
                                src = np.stack([src] * 3, axis=-1)
                            elif src.shape[2] == 4:
                                src = src[:, :, :3]
                        else:
                            logger.warning(
                                f"BLACKFIX2: extraction failed twice at t={t:.3f} "
                                f"(src_dur={self.source_duration}) -> black fallback")
                            return np.zeros((target_h, target_w, 3), dtype=np.uint8)
                    except Exception as _re:
                        logger.warning(f"BLACKFIX2: retry failed at t={t:.3f}: {_re}")
                        return np.zeros((target_h, target_w, 3), dtype=np.uint8)
            except Exception as _e:
                logger.warning(f"BLACKFIX2: make_frame exception at t={t:.3f}: {_e}")
                return np.zeros((target_h, target_w, 3), dtype=np.uint8)
            
            sw, sh = src.shape[1], src.shape[0]
            
            # Polaroid frame mode takes priority — use frame renderer, skip composition modes
            if _frame_renderer is not None:
                from PIL import Image as _PILImage
                src_pil = _PILImage.fromarray(src)
                framed = _frame_renderer(src_pil, target_w, target_h)
                result = np.array(framed)
                # Draw visible border around polaroid frame area
                _bw = 10
                _cw, _ch = target_w, target_h
                _nb = (result.max(axis=2) > 18)
                if _nb.any():
                    _ys, _xs = np.where(_nb)
                    _x0, _x1 = int(_xs.min()), int(_xs.max())
                    _y0, _y1 = int(_ys.min()), int(_ys.max())
                    _x0c = max(0, _x0 - _bw)
                    _x1c = min(_cw - 1, _x1 + _bw)
                    _y0c = max(0, _y0 - _bw)
                    _y1c = min(_ch - 1, _y1 + _bw)
                    result[_y0c:_y0, _x0:_x1+1] = 0
                    result[_y1+1:_y1c+1, _x0:_x1+1] = 0
                    result[_y0:_y1+1, _x0c:_x0] = 0
                    result[_y0:_y1+1, _x1+1:_x1c+1] = 0
            elif self.composition_mode == "extended":
                scale = max(target_w/sw, target_h/sh)
                nw, nh = int(sw*scale), int(sh*scale)
                resized = self._resize(src, nw, nh)
                xo = (nw - target_w)//2
                yo = (nh - target_h)//2
                result = resized[yo:yo+target_h, xo:xo+target_w]
            elif self.composition_mode == "cinematic_bg":
                bg_scale = max(target_w/sw, target_h/sh)
                bg = self._resize(src, int(sw*bg_scale), int(sh*bg_scale))
                xo = (bg.shape[1]-target_w)//2
                yo = (bg.shape[0]-target_h)//2
                bg = bg[yo:yo+target_h, xo:xo+target_w]
                from PIL import ImageFilter
                pil = Image.fromarray(bg)
                pil = pil.filter(ImageFilter.GaussianBlur(max(target_w,target_h)//100))
                bg = np.array(pil)
                max_w = target_w
                max_h = int(target_h * 0.85)
                scale = min(max_w / sw, max_h / sh) if sw > 0 and sh > 0 else 1.0
                clip_w = max(1, int(sw * scale))
                clip_h = max(1, int(sh * scale))
                rc = self._resize(src, clip_w, clip_h)
                x_off = (target_w - clip_w)//2
                y_off = (target_h - clip_h)//2
                bg[y_off:y_off+clip_h, x_off:x_off+clip_w] = rc
                result = bg
            else:
                scale = max(target_w/sw, target_h/sh)
                nw, nh = int(sw*scale), int(sh*scale)
                resized = self._resize(src, nw, nh)
                xo = max(0, (nw-target_w)//2)
                yo = max(0, (nh-target_h)//2)
                result = resized[yo:yo+target_h, xo:xo+target_w]
            
            # Apply effects via the shared effects function
            result = apply_effects_to_frame(
                result, self.pack, t, int(t*self.fps),
                self.seed + int(t*100), self.cfg,
                motion=getattr(self, "motion_plan", None))
            return result.astype(np.uint8)
        
        return (VideoClip(make_frame, duration=self.duration)
                .with_fps(self.fps)
                .with_duration(self.duration)
                .with_start(start_time))
    
    def _resize(self, img, w, h):
        from PIL import Image
        return np.array(Image.fromarray(img).resize((w, h), Image.LANCZOS))



def compose_clips_to_video(
    selected_clips: List[Dict],
    narration_duration: float,
    cfg: Any,
    seed: int = 42,
    pack: str = "dark_luxury",
    add_music: bool = True,
    add_sfx: bool = True,
    voice_clip: Any = None,
    frame_mode: str = None,
    frame_style: str = None,
) -> Any:
    """
    Compose multiple clips into a single 9:16 video track.

    Each clip gets:
      - Intelligent 9:16 composition (mode chosen per clip)
      - Subtle camera movement
      - Pack-specific effects
      - Smooth transitions

    frame_mode: if "polaroid", each clip is rendered inside a dark
      rounded film-style frame preserving source aspect ratio.

    Returns CompositeVideoClip(1080x1920) without audio.
    Audio is mixed separately.
    """
    from moviepy import VideoClip, CompositeVideoClip, ImageClip
    
    target_w, target_h = cfg.width, cfg.height
    fps = cfg.fps
    
    # Calculate per-clip duration based on narration pacing
    # Shorter clips for emphasis, longer for emotional statements
    num_clips = len(selected_clips)
    if num_clips == 0:
        return CompositeVideoClip([], size=(target_w, target_h))
    
    # ── Standard segment duration (Phase 5) ────────────────────────────────
    # Every selected clip gets a FIXED segment length (default 2.5s = 75 frames
    # @ 30fps). Only the FINAL segment is shortened to match the narration
    # exactly, so the video never has a black tail. Clips are cycled if more
    # segments are needed than were supplied.
    seg = float(getattr(cfg, "clip_segment_seconds", 2.5) or 2.5)
    if seg <= 0.1:
        seg = 2.5
    n_needed = max(1, int(math.ceil(narration_duration / seg)))
    selected_clips = [selected_clips[i % num_clips] for i in range(n_needed)]
    clip_durations = [seg] * n_needed
    clip_durations[-1] = max(0.1, min(seg, narration_duration - seg * (n_needed - 1)))
    
    # Render each clip
    clip_tracks = []
    current_time = 0.0
    
    # ── Resolve the frame choice ONCE for the whole video ───────────────
    # Every clip then shares one treatment, so a video can no longer mix
    # frame styles (the Polaroid path previously re-picked per segment).
    _resolved_frame_style = None
    _fm = (frame_mode or "").strip().lower()
    if _fm:
        if _fm in ("crt", "crt_a", "crt_b", "crt_c"):
            _resolved_frame_style = "crt_" + (_fm[4:] if len(_fm) > 3 else "a")
        elif _fm == "polaroid":
            from shine.cinematic_engine.polaroid_frames import pick_frame_style
            _resolved_frame_style = pick_frame_style(random.Random(seed), seed)
        else:
            _resolved_frame_style = _fm   # validated (or rejected) in render()
        logger.info(f"Frame resolved for whole video: {_resolved_frame_style!r}")

    for i, clip_info in enumerate(selected_clips):
        clip_path = clip_info.get("path", "")
        if not clip_path or not os.path.exists(clip_path):
            logger.warning(f"Clip {i} not found: {clip_path}")
            continue
        
        dur = clip_durations[i]
        clip_seed = seed + i * 1000
        
        try:
            compositor = ClipCompositor(
                clip_path=clip_path,
                duration=dur,
                cfg=cfg,
                seed=clip_seed,
                pack=pack,
                target_w=target_w,
                target_h=target_h,
                fps=fps,
            )
            
            clip = compositor.render(frame_mode=frame_mode,
                                     frame_style=_resolved_frame_style,
                                     start_time=current_time)
            clip_tracks.append(clip)
            
            logger.info(
                f"Clip {i+1}/{num_clips}: {os.path.basename(clip_path)} → "
                f"{dur:.2f}s | mode={compositor.composition_mode} | "
                f"face={compositor.has_face}"
            )
            
            current_time += dur
        except Exception as e:
            logger.error(f"Clip {i} composition failed: {e}")
            traceback.print_exc()
    
    # Composite all clips
    if clip_tracks:
        video = CompositeVideoClip(clip_tracks, size=(target_w, target_h))
        video = video.with_duration(narration_duration)
    else:
        # Fallback: black frame
        logger.warning("No clips rendered — using black fallback")
        def make_black(t):
            return np.zeros((target_h, target_w, 3), dtype=np.uint8)
        video = VideoClip(make_black, duration=narration_duration).with_fps(fps)
    
    return video


# ═══════════════════════════════════════════════════════════════════════════════
# INTEGRATION HOOK for k.py
# ═══════════════════════════════════════════════════════════════════════════════

def resolve_clips_or_images(
    data: Dict,
    cfg: Any,
    tmp_dir: str,
) -> Tuple[List[str], List[Dict]]:
    """
    RESOLVE CLIP OR IMAGE SOURCES from the request data.
    
    Priority:
      1. If data has `clips` (list of clip dicts with paths) → use clips
      2. If data has `clip_library` (path to clip library) → scan + select clips
      3. Fallback: `bg_image_urls` (existing behavior) → use images
    
    Returns:
      (source_paths, source_info)
        source_paths: list of file paths (for existing image loop compatibility)
        source_info: list of clip dicts (with path, duration, source, width, height)
    
    If using images, source_info is empty and source_paths contains image paths.
    If using clips, source_paths contains clip paths and source_info has full metadata.
    """
    # --- CLIP MODE ---
    if data.get("clips"):
        # Direct clip list provided
        clip_list = data["clips"]
        clip_paths = []
        clip_info = []
        for c in clip_list:
            path = c.get("path", "")
            if os.path.exists(path):
                clip_paths.append(path)
                info = {
                    "path": path,
                    "duration": c.get("duration", 2.0),
                    "source": c.get("source", os.path.basename(path)),
                    "width": c.get("width", 1920),
                    "height": c.get("height", 1080),
                }
                clip_info.append(info)
            else:
                logger.warning(f"Clip not found: {path}")
        
        if clip_paths:
            logger.info(f"Using {len(clip_paths)} provided clips")
            return clip_paths, clip_info
    
    if data.get("clip_library"):
        # Scan clip library
        library_path = data["clip_library"]
        if os.path.exists(library_path):
            # USE THE WHOLE LIBRARY (was capped at 100) so no clip is left out.
            # Choose the number of clips this video NEEDS (with headroom), not
            # the whole library: selecting all 224 made every render's pool
            # identical and wasted work. The eligible POOL is still the whole
            # library; only the drawn sample is bounded.
            _seg = float(getattr(cfg, "clip_segment_seconds", 2.5) or 2.5)
            _want = float(data.get("duration") or 0) or 30.0
            _need = max(1, int(math.ceil(_want / _seg)))
            num_clips = data.get("num_clips") or max(_need * 3, 30)
            seed = data.get("seed", 42)
            narration = data.get("text", data.get("explanation", ""))
            
            selected = select_clips(
                library_path, num_clips,
                duration=data.get("duration", 30),
                seed=seed,
                narration_text=narration,
                pack=data.get("pack", "dark_luxury"),
            )
            
            clip_paths = [c["path"] for c in selected]
            logger.info(f"Selected {len(clip_paths)} clips from library {library_path}")
            return clip_paths, selected
    
    # --- IMAGE FALLBACK (existing behavior) ---
    bg_image_urls_raw = data.get("bg_image_urls", "")
    image_paths = []
    
    if isinstance(bg_image_urls_raw, str):
        raw_items = [p.strip() for p in bg_image_urls_raw.split(",") if p.strip()]
    elif bg_image_urls_raw:
        raw_items = list(bg_image_urls_raw)
    else:
        raw_items = []
    
    download_dir = os.path.join(tmp_dir, "downloaded_bg")
    os.makedirs(download_dir, exist_ok=True)
    
    for item in raw_items:
        if not item:
            continue
        if item.startswith(("http://", "https://", "data:image/")):
            from k_shine_pre_cinematic_backup import download_image_from_url  # type: ignore
            local = download_image_from_url(item, download_dir)
            if local:
                image_paths.append(local)
        elif os.path.exists(item):
            image_paths.append(item)
    
    # Fallback to backgrounds_dir
    if not image_paths and os.path.exists(cfg.backgrounds_dir):
        for f in os.listdir(cfg.backgrounds_dir):
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                image_paths.append(os.path.join(cfg.backgrounds_dir, f))
        logger.info(f"Using {len(image_paths)} local backgrounds")
    
    if image_paths:
        logger.info(f"Using {len(image_paths)} background images (clip mode not requested)")
    
    return image_paths, []


# ═══════════════════════════════════════════════════════════════════════════════
# PACK REGISTRY (10 cinematic packs)
# ═══════════════════════════════════════════════════════════════════════════════

PACK_REGISTRY = {
    "dark_luxury": {
        "name": "Dark Luxury",
        "crop_bias": "center",
        "camera_movement": "slow_push",
        "effects": ["grain", "vignette", "halation", "bloom"],
        "effect_probabilities": {
            "grain": 0.90,
            "vignette": 0.75,
            "halation": 0.45,
            "bloom": 0.38,
            "chromatic_aberration": 0.30,
            "light_leak": 0.20,
        },
        "caption_font": "PlayfairDisplay-Bold.ttf",
        "caption_color": (245, 245, 240),  # Soft Antique Cream
        "keyword_color": (212, 175, 55),     # Polished Liquid Gold #D4AF37
        "music_category": "dark",
        "sfx_category": "ambient",
        "transition": "crossfade",
        "transition_duration": 0.4,
        "grain_intensity": (0.04, 0.12),
        "halation_intensity": (0.05, 0.20),
        "chromatic_intensity": (0.05, 0.20),
    },
    "cinematic": {
        "name": "Cinematic",
        "crop_bias": "center",
        "camera_movement": "slow_zoom",
        "effects": ["grain", "bloom", "vignette", "lens_flare"],
        "effect_probabilities": {
            "grain": 0.80,
            "bloom": 0.30,
            "vignette": 0.60,
            "lens_flare": 0.10,
        },
        "caption_font": "Montserrat-ExtraBold.ttf",
        "caption_color": (255, 255, 255),
        "keyword_color": (255, 200, 100),
        "music_category": "cinematic",
        "sfx_category": "transition",
        "transition": "crossfade",
        "transition_duration": 0.3,
        "grain_intensity": (0.03, 0.08),
        "bloom_intensity": (0.05, 0.15),
    },
    "halation": {
        "name": "Halation",
        "crop_bias": "center",
        "camera_movement": "static",
        "effects": ["halation", "bloom", "grain", "chromatic_aberration", "film_flicker"],
        "effect_probabilities": {
            "halation": 0.50,
            "bloom": 0.40,
            "grain": 0.80,
            "chromatic_aberration": 0.25,
            "film_flicker": 0.30,
            "vignette": 0.40,
        },
        "caption_font": "CormorantGaramond.ttf",
        "caption_color": (255, 240, 220),
        "keyword_color": (255, 200, 150),
        "music_category": "emotional",
        "sfx_category": "ambient",
        "transition": "crossfade",
        "transition_duration": 0.5,
        "halation_intensity": (0.10, 0.30),
    },
    "dream": {
        "name": "Dream",
        "crop_bias": "center",
        "camera_movement": "slow_float",
        "effects": ["soft_blur", "bloom", "grain", "light_leak", "vignette", "purple_tint"],
        "effect_probabilities": {
            "soft_blur": 0.60,
            "bloom": 0.40,
            "grain": 0.70,
            "light_leak": 0.30,
            "vignette": 0.50,
            "purple_tint": 0.40,
        },
        "caption_font": "DM-Sans.ttf",
        "caption_color": (220, 220, 255),
        "keyword_color": (180, 180, 255),
        "music_category": "ambient",
        "sfx_category": "ambient",
        "transition": "blur",
        "transition_duration": 0.6,
    },
    "glitch": {
        "name": "Glitch",
        "crop_bias": "center",
        "camera_movement": "static",
        "effects": ["rgb_split", "chromatic_aberration", "scanlines", "digital_jitter", "stutter"],
        "effect_probabilities": {
            "rgb_split": 0.15,
            "chromatic_aberration": 0.20,
            "scanlines": 0.30,
            "digital_jitter": 0.15,
            "stutter": 0.08,
            "flash_frame": 0.05,
            "grain": 0.60,
        },
        "caption_font": "SpaceGrotesk-Bold.ttf",
        "caption_color": (100, 255, 200),
        "keyword_color": (255, 100, 100),
        "music_category": "energetic",
        "sfx_category": "glitch",
        "transition": "glitch",
        "transition_duration": 0.15,
    },
    "analog": {
        "name": "Analog",
        "crop_bias": "center",
        "camera_movement": "gate_weave",
        "effects": ["film_grain", "vhs_noise", "scanlines", "gate_weave", "dust", "flicker", "chromatic_shift"],
        "effect_probabilities": {
            "film_grain": 0.90,
            "vhs_noise": 0.50,
            "scanlines": 0.60,
            "gate_weave": 0.40,
            "dust": 0.50,
            "flicker": 0.30,
            "chromatic_shift": 0.20,
        },
        "caption_font": "Roboto-Mono.ttf",
        "caption_color": (200, 200, 200),
        "keyword_color": (255, 180, 100),
        "music_category": "ambient",
        "sfx_category": "ambient",
        "transition": "film_burn",
        "transition_duration": 0.4,
    },
    "velocity": {
        "name": "Velocity",
        "crop_bias": "dynamic",
        "camera_movement": "speed_ramp",
        "effects": ["speed_ramp", "motion_blur", "punch_zoom", "shake", "whip_transition", "impact_frame", "flash"],
        "effect_probabilities": {
            "speed_ramp": 0.30,
            "motion_blur": 0.50,
            "punch_zoom": 0.25,
            "shake": 0.30,
            "whip_transition": 0.15,
            "impact_frame": 0.10,
            "flash": 0.10,
        },
        "caption_font": "Anton.ttf",
        "caption_color": (255, 255, 255),
        "keyword_color": (255, 50, 50),
        "music_category": "energetic",
        "sfx_category": "impact",
        "transition": "whip",
        "transition_duration": 0.1,
    },
    "emotional": {
        "name": "Emotional",
        "crop_bias": "center",
        "camera_movement": "slow_zoom",
        "effects": ["muted_grade", "soft_grain", "subtle_bloom", "vignette", "soft_light_leak", "film_flicker"],
        "effect_probabilities": {
            "muted_grade": 0.80,
            "soft_grain": 0.70,
            "subtle_bloom": 0.30,
            "vignette": 0.60,
            "soft_light_leak": 0.20,
            "film_flicker": 0.25,
        },
        "caption_font": "Libre-Baskerville.ttf",
        "caption_color": (240, 240, 245),
        "keyword_color": (200, 180, 220),
        "music_category": "emotional",
        "sfx_category": "ambient",
        "transition": "crossfade",
        "transition_duration": 0.5,
    },
    "energy": {
        "name": "Energy",
        "crop_bias": "dynamic",
        "camera_movement": "punch",
        "effects": ["high_contrast", "punch_zoom", "shake", "sharpen", "flash", "glow", "speed_ramp", "motion_blur", "impact_transition"],
        "effect_probabilities": {
            "high_contrast": 0.70,
            "punch_zoom": 0.30,
            "shake": 0.40,
            "sharpen": 0.60,
            "flash": 0.20,
            "glow": 0.25,
            "speed_ramp": 0.25,
            "motion_blur": 0.35,
            "impact_transition": 0.10,
        },
        "caption_font": "BebasNeue.ttf",
        "caption_color": (255, 255, 255),
        "keyword_color": (255, 200, 0),
        "music_category": "energetic",
        "sfx_category": "impact",
        "transition": "impact",
        "transition_duration": 0.08,
    },
    "minimal": {
        "name": "Minimal",
        "crop_bias": "center",
        "camera_movement": "static",
        "effects": ["subtle_grade", "tiny_grain", "vignette", "slow_zoom", "clean_sharpen"],
        "effect_probabilities": {
            "subtle_grade": 0.60,
            "tiny_grain": 0.50,
            "vignette": 0.40,
            "slow_zoom": 0.30,
            "clean_sharpen": 0.40,
        },
        "caption_font": "Inter-SemiBold.ttf",
        "caption_color": (255, 255, 255),
        "keyword_color": (255, 255, 255),
        "music_category": "minimal",
        "sfx_category": "none",
        "transition": "hard_cut",
        "transition_duration": 0.0,
    },
}


# ── Lightweight effect-library packs (16 four-effect packs) ──────────────
# Registered ALONGSIDE the production packs. Existing packs are never
# overwritten and `dark_luxury` remains the default.
try:
    from .effects.lightweight import build_lightweight_packs as _build_lw_packs
    _LW_PACKS = _build_lw_packs()
    for _pid, _pdef in _LW_PACKS.items():
        if _pid not in PACK_REGISTRY:
            PACK_REGISTRY[_pid] = _pdef
    logger.info("Lightweight packs registered: %d (registry now %d packs)",
                len(_LW_PACKS), len(PACK_REGISTRY))
except Exception:
    logger.warning("lightweight pack registration failed", exc_info=True)


def get_pack(name: str) -> Dict:
    """Get pack configuration by name. Returns dark_luxury if not found."""
    return PACK_REGISTRY.get(name, PACK_REGISTRY["dark_luxury"])


def list_packs() -> List[str]:
    """List all available pack names."""
    return list(PACK_REGISTRY.keys())


def pick_random_pack(seed: int) -> str:
    """Deterministically pick a random pack by seed.

    Restricted to production packs: the lightweight effect-library packs are
    opt-in by name and must not leak into random selection.
    """
    rng = random.Random(seed)
    packs = [p for p in list_packs()
             if not PACK_REGISTRY.get(p, {}).get("lightweight_pack")]
    return rng.choice(packs or ["dark_luxury"])


# ═══════════════════════════════════════════════════════════════════════════════
# PHASE 1 — PER-CLIP DETERMINISTIC MOTION PLAN
# ═══════════════════════════════════════════════════════════════════════════════
# Geometric (pixel-moving) effects used to re-draw their amplitude from the
# per-frame RNG, so displacement teleported every frame. These effects now take
# their ON/OFF decision and their amplitude ONCE per clip (derived from the clip
# seed) and then follow a continuous time envelope. Impulse effects
# (flash / stutter / dust / digital_jitter / impact_frame) keep the per-frame
# coin flip -- rarity is part of their identity.
_MOTION_EFFECTS = ("shake", "gate_weave", "whip_transition", "motion_blur",
                   "punch_zoom", "speed_ramp", "slow_zoom")


def build_motion_plan(pack: Dict, seed: int, boost: float = 1.6) -> Dict:
    """Deterministic per-clip motion plan for the geometric effects.

    ON/OFF keeps the same density semantics as the coin flip it replaces
    (rng() < prob * effect_boost) but is decided once for the whole clip, so an
    effect cannot appear/disappear between adjacent frames.
    """
    rng = random.Random((int(seed) * 2654435761) & 0xFFFFFFFF)
    probs = pack.get("effect_probabilities", {})
    on, amp, phase, rate = {}, {}, {}, {}
    for name in _MOTION_EFFECTS:
        p = min(1.0, float(probs.get(name, 0.0)) * float(boost or 1.0))
        on[name] = rng.random() < p
        amp[name] = rng.uniform(0.55, 1.0)
        phase[name] = rng.uniform(0.0, 2.0 * math.pi)
        rate[name] = rng.uniform(0.10, 0.22)          # Hz: slow, continuous
    return {"on": on, "amp": amp, "phase": phase, "rate": rate, "seed": int(seed)}


def _motion_amp(motion, name: str, lo: float, hi: float, rng: random.Random) -> float:
    """Per-clip constant amplitude for a geometric effect; falls back to the
    legacy per-frame draw when no motion plan is supplied."""
    if motion is None:
        return rng.uniform(lo, hi)
    return lo + (hi - lo) * float(motion["amp"].get(name, 1.0))


# ═══════════════════════════════════════════════════════════════════════════════
# EFFECT APPLICATION (per-frame effects for clips)
# ═══════════════════════════════════════════════════════════════════════════════

# Effect-id aliases. Production packs reference these ids, but the actual
# implementations live under a different name (or in the lightweight library).
_EFFECT_ALIASES = {
    "film_grain": "grain",
    "tiny_grain": "grain",
    "soft_grain": "grain",
    "flicker": "film_flicker",
    "flash_frame": "flash",
    "impact_transition": "impact_frame",
    "purble_tint": "purple_tint",   # back-compat: old misspelling
    # FIX (Phase 3C): these used to map to human-readable DISPLAY names that
    # matched no implementation branch, so they silently did nothing -- which
    # cost `emotional` its desaturation and `minimal` its grade/zoom identity.
    "muted_grade": "muted_grade",
    "subtle_grade": "muted_grade",     # same implementation branch
    "slow_zoom": "slow_zoom",          # implemented below
}


def apply_effects_to_frame(
    frame: np.ndarray,
    pack: Dict,
    t: float,
    frame_n: int,
    seed: int,
    cfg: Any,
    motion: Dict = None,
) -> np.ndarray:
    """
    Apply pack-specific effects to a single frame.
    
    Effects are applied in order with controlled probability.
    Randomized per frame using seed + frame_n.
    """
    result = frame.astype(np.float32)
    rng = random.Random(seed + frame_n)

    # Global effect density + strength boost so the grade is clearly visible.
    # 1.6 = +60%. Set cfg.effect_boost = 1.0 for the original behaviour.
    _boost = float(getattr(cfg, "effect_boost", 1.6) or 1.0)

    # Collect effects to apply based on probabilities
    effects_to_apply = []
    for effect_name, prob in pack.get("effect_probabilities", {}).items():
        if motion is not None and effect_name in _MOTION_EFFECTS:
            # PHASE 1: geometric effects are decided once per clip, not per frame.
            if motion["on"].get(effect_name):
                effects_to_apply.append(effect_name)
        elif rng.random() < min(1.0, prob * _boost):
            effects_to_apply.append(effect_name)

    # Apply each effect
    for effect_name in effects_to_apply:
        result = _apply_single_effect(result, effect_name, pack, t, frame_n,
                                     rng, cfg, motion=motion)

    # Scale the combined contribution so the effect is visible on screen
    if _boost != 1.0 and effects_to_apply:
        # RANGE-PRESERVING boost (Phase 3B): the original multiplied the whole
        # deviation by _boost and hard-clipped (0,255), which extrapolated dark
        # deviations below zero and INVENTED pure black the source never had.
        # Only the brightening deviation is boosted now (see below).
        _base0 = frame.astype(np.float32)
        _dev = result - _base0
        # Boost the BRIGHTENING deviation only. Amplifying negative deviations
        # (darkening) pushed pixels to 0 and invented pure black the source never
        # had; brightening is what makes the grade read on screen. Range-safe:
        # the result can never fall below the un-boosted value.
        result = _base0 + np.where(_dev > 0, _dev * _boost, _dev)

    # Clamp and convert back
    result = np.clip(result, 0, 255).astype(np.uint8)
    return result


def _apply_single_effect(
    frame: np.ndarray,
    effect_name: str,
    pack: Dict,
    t: float,
    frame_n: int,
    rng: random.Random,
    cfg: Any,
    motion: Dict = None,
) -> np.ndarray:
    """Apply a single effect to a frame."""
    effect_name = _EFFECT_ALIASES.get(effect_name, effect_name)
    result = frame.copy()
    h, w = frame.shape[:2]
    
    if effect_name == "grain":
        # Film grain
        intensity = rng.uniform(*pack.get("grain_intensity", (0.03, 0.08)))
        # intensity is a fraction of 255 (0.04-0.12) -> scale to real levels
        # FIX (Phase 3C): standard_normal has std=1, so intensity*255 produced a
        # noise std of 10-31 on a 0-255 signal - 3-8x normal film grain -
        # which swamped every pack's identity (7-17x the source detail).
        # 64 keeps a real film-grain texture without destroying the grade.
        # REPRODUCIBILITY (Phase 3C): was the GLOBAL np.random, so a fixed render
        # seed still produced different grain every run. Use this frame's seeded
        # rng instead -- same seed reproduces, different seeds vary naturally.
        _grng = np.random.default_rng(rng.randrange(1 << 30))
        noise = _grng.standard_normal((h, w, 3)).astype(np.float32) * intensity * 64.0
        result = result + noise
    
    elif effect_name == "halation":
        # Warm glow around highlights
        intensity = rng.uniform(*pack.get("halation_intensity", (0.05, 0.20)))
        luminance = np.mean(result, axis=2)
        highlight_mask = np.clip((luminance - 160) / 55, 0, 1)
        warm = np.array([1.0, 0.85, 0.5], dtype=np.float32)
        result = result + highlight_mask[..., np.newaxis] * warm * intensity * 255.0
    
    elif effect_name == "bloom":
        # Soft bloom on bright areas
        intensity = rng.uniform(0.05, 0.15)
        bright = np.mean(result, axis=2) > 180
        if bright.any():
            from PIL import Image, ImageFilter
            bright_img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
            bloom = bright_img.filter(ImageFilter.GaussianBlur(radius=6))
            bloom_arr = np.array(bloom).astype(np.float32) * intensity
            result = result + bloom_arr
    
    elif effect_name == "vignette":
        # Darken corners
        intensity = rng.uniform(0.15, 0.40)
        Y, X = np.ogrid[:h, :w]
        cx, cy = w / 2, h / 2
        dist = np.sqrt((X - cx)**2 + (Y - cy)**2) / (np.sqrt(cx**2 + cy**2))
        vignette = np.clip(1.0 - dist * intensity, 0, 1)
        result = result * vignette[..., np.newaxis]
    
    elif effect_name == "chromatic_aberration":
        # Color fringe — shift R and B channels slightly
        intensity = rng.uniform(*pack.get("chromatic_intensity", (0.05, 0.20)))
        shift = int(3 * intensity * 10)
        r = np.roll(result[:, :, 0], shift, axis=1)
        b = np.roll(result[:, :, 2], -shift, axis=1)
        result[:, :, 0] = r
        result[:, :, 2] = b
    
    elif effect_name == "light_leak":
        # Diagonal light sweep
        intensity = rng.uniform(0.05, 0.15)
        angle = rng.uniform(0, math.pi)
        Y, X = np.ogrid[:h, :w]
        diag = X * math.cos(angle) + Y * math.sin(angle)
        leak = np.exp(-np.abs(diag - w * 0.3) / (w * 0.15)) * intensity * 255.0
        warm_color = np.array([1.0, 0.7, 0.3], dtype=np.float32)
        result = result + leak[..., np.newaxis] * warm_color
    
    elif effect_name == "slow_zoom":
        # Slow, gentle push-in. CROP-TO-FILL (resize up then centre-crop) so it
        # can never shrink the frame onto a black canvas. `speed` is driven by
        # t directly, giving a steady drift rather than a pulse.
        from PIL import Image
        _amt = _motion_amp(motion, "slow_zoom", 0.02, 0.06, rng)
        scale = 1.0 + _amt * (0.5 + 0.5 * math.sin(t * 0.6))
        big_w = max(w, int(round(w * scale)))
        big_h = max(h, int(round(h * scale)))
        _img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        _sc = _img.resize((big_w, big_h), Image.LANCZOS)
        _cx = (big_w - w) // 2
        _cy = (big_h - h) // 2
        result = np.array(_sc.crop((_cx, _cy, _cx + w, _cy + h))).astype(np.float32)

    elif effect_name == "soft_blur":
        # Subtle gaussian blur
        from PIL import Image, ImageFilter
        blur_radius = rng.uniform(1, 3)
        img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        blurred = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
        blur_arr = np.array(blurred).astype(np.float32)
        # Mix: 70% original, 30% blurred
        result = result * 0.7 + blur_arr * 0.3
    
    elif effect_name == "rgb_split":
        # RGB channel split for glitch effect
        intensity = rng.uniform(0.02, 0.08)
        # was int(5*i*10) -> always 1-2px; make the split actually visible
        shift = max(2, int(5 * intensity * 10 * 3))
        r = np.roll(result[:, :, 0], shift, axis=1)
        result[:, :, 0] = r
    
    elif effect_name == "scanlines":
        # Horizontal scanlines
        intensity = rng.uniform(0.05, 0.15)
        scanline_pattern = np.ones(h, dtype=np.float32)
        scanline_pattern[::2] = 1.0 - intensity
        result = result * scanline_pattern[:, np.newaxis, np.newaxis]
    
    elif effect_name == "motion_blur":
        # Simple motion blur via horizontal roll
        intensity = _motion_amp(motion, "motion_blur", 0.1, 0.3, rng)
        kernel_size = int(5 * intensity * 10)
        if kernel_size > 1:
            result = np.roll(result, kernel_size // 2, axis=1)
    
    elif effect_name == "punch_zoom":
        # Quick zoom pulse - CROP-TO-FILL. Scale UP then centre-crop so the
        # frame is never shrunk onto a black canvas (that produced black bars).
        # scale stays in [1.0, 1.0+intensity]: zoom-in only, same pulse.
        # SLOWED (Phase 3C): sin(t*3) pulses ~3x/sec, part of the measured
        # jitter in velocity/energy. sin(t*1.2) is a smooth push.
        intensity = _motion_amp(motion, "punch_zoom", 0.04, 0.10, rng)
        scale = 1.0 + intensity * (0.5 + 0.5 * math.sin(t * 1.2))
        from PIL import Image
        big_w = max(w, int(round(w * scale)))
        big_h = max(h, int(round(h * scale)))
        img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        scaled = img.resize((big_w, big_h), Image.LANCZOS)
        cx = (big_w - w) // 2
        cy = (big_h - h) // 2
        result = np.array(scaled.crop((cx, cy, cx + w, cy + h))).astype(np.float32)
    
    elif effect_name == "shake":
        # Camera shake
        # REDUCED (Phase 3C): amplitude halved - shake stacked on the zoom
        # pulse was a large part of the measured frame-to-frame jitter.
        if motion is not None:
            # PHASE 1: per-clip amplitude + continuous envelope, 8 px hard limit
            # (0.4% of width); the frame no longer teleports between frames.
            _a = 8.0 * float(motion["amp"].get("shake", 1.0))
            _ph = float(motion["phase"].get("shake", 0.0))
            _rt = float(motion["rate"].get("shake", 0.15))
            dx = int(_a * math.sin(t * _rt * 2 * math.pi + _ph))
            dy = int(_a * 0.6 * math.cos(t * _rt * 2 * math.pi * 0.71 + _ph))
        else:
            intensity = rng.uniform(0.01, 0.03)
            dx = int(w * intensity * rng.uniform(-1, 1))
            dy = int(h * intensity * rng.uniform(-1, 1))
        result = np.roll(result, (dy, dx), axis=(0, 1))
    
    elif effect_name == "sharpen":
        # Simple sharpen via unsharp mask
        from PIL import Image, ImageFilter
        img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        blurred = img.filter(ImageFilter.GaussianBlur(radius=2))
        blur_arr = np.array(blurred).astype(np.float32)
        amount = rng.uniform(0.2, 0.5)
        result = result + (result - blur_arr) * amount
    
    elif effect_name == "flash":
        # Bright flash
        intensity = rng.uniform(0.1, 0.3)
        result = result + intensity * 255
    
    elif effect_name == "glow":
        # Bright area glow
        intensity = rng.uniform(0.05, 0.12)
        from PIL import Image, ImageFilter
        bright_mask = np.mean(result, axis=2) > 160
        if bright_mask.any():
            img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
            glow = img.filter(ImageFilter.GaussianBlur(radius=10))
            glow_arr = np.array(glow).astype(np.float32) * intensity
            result = result + glow_arr
    
    elif effect_name == "high_contrast":
        # Increase contrast via a smoothstep S-curve.
        # The previous linear stretch around the GLOBAL frame mean
        # (out = mean + (in-mean)*k) drove every pixel below about
        # mean*(1 - 1/k) negative, which np.clip then turned into PURE BLACK -
        # crushing dark regions into black bands. An S-curve raises mid-tone
        # contrast while leaving the black and white points fixed, so nothing
        # is clipped and no artificial black is created.
        intensity = rng.uniform(0.1, 0.3)
        _x = np.clip(result, 0, 255) / 255.0
        _s = _x * _x * (3.0 - 2.0 * _x)          # smoothstep S-curve
        result = np.clip(_x + (_s - _x) * intensity * 2.0, 0, 1) * 255.0
    
    elif effect_name in ("muted_grade", "subtle_grade"):
        # Mute saturation
        from PIL import Image, ImageEnhance
        img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        enhancer = ImageEnhance.Color(img)
        factor = rng.uniform(0.5, 0.8)
        muted = enhancer.enhance(factor)
        result = np.array(muted).astype(np.float32)
    
    elif effect_name in ("purple_tint", "purble_tint"):
        # Purple/blue atmosphere
        intensity = rng.uniform(0.03, 0.08)
        purple = np.array([0.3, 0.2, 0.5], dtype=np.float32)
        # intensity is a fraction of full-scale: scale to 0-255 levels
        result = result + intensity * purple * 255.0
    
    elif effect_name == "film_flicker":
        # Subtle brightness flicker
        intensity = rng.uniform(0.02, 0.05)
        flicker = 1.0 + intensity * math.sin(t * 20.0 * math.pi)
        result = result * flicker
    
    elif effect_name == "stutter":
        # Occasional frame hold (simulate stutter)
        if rng.random() < 0.05:
            # Repeat previous frame effect — just darken slightly
            result = result * 0.9
    
    elif effect_name == "impact_frame":
        # Impact flash + shake
        result = result + 0.2 * 255
        result = np.roll(result, 3, axis=0)
    
    elif effect_name == "whip_transition":
        # Whip-like motion blur
        # FIX (Phase 3C): a 30-50% frame-width roll applied PER FRAME made the
        # image teleport (measured 215px/frame in velocity vs <=14px in every
        # other pack). A whip pan is a brief swish, so use a small magnitude and
        # a smooth temporal envelope -- the whip character is kept, the jolt is not.
        if motion is not None:
            # PHASE 1: per-clip amplitude, hard-limited to 3% of frame width
            # (was up to 12% = 230 px per frame); the 12 rad/s swish cadence and
            # the smooth envelope are kept.
            _a = w * 0.03 * float(motion["amp"].get("whip_transition", 1.0))
            _ph = float(motion["phase"].get("whip_transition", 0.0))
            displacement = int(_a * (0.5 + 0.5 * math.sin(t * 6.0 + _ph)))
        else:
            intensity = rng.uniform(0.05, 0.12)
            _env = 0.5 + 0.5 * math.sin(t * 12.0)   # eases in/out, never a jump
            displacement = int(w * intensity * _env)
        result = np.roll(result, displacement, axis=1)
    
    elif effect_name == "digital_jitter":
        # Blocky jitter
        block_size = rng.choice([4, 8, 16])
        for y in range(0, h, block_size):
            for x in range(0, w, block_size):
                if rng.random() < 0.1:
                    result[y:min(y+block_size, h), x:min(x+block_size, w)] = \
                        result[y:min(y+block_size, h), x:min(x+block_size, w)] * 0.8
    
    elif effect_name == "dust":
        # Dust specks
        intensity = rng.uniform(0.02, 0.05)
        dust_rng = np.random.RandomState(rng.randint(0, 2**31 - 1))
        n_dust = int(w * h * intensity)
        for _ in range(n_dust):
            dx = dust_rng.randint(0, w)
            dy = dust_rng.randint(0, h)
            ds = dust_rng.randint(1, 4)
            bright = dust_rng.random() > 0.5
            if bright:
                result[dy:dy+ds, dx:dx+ds] = np.clip(result[dy:dy+ds, dx:dx+ds] + 0.3, 0, 255)
            else:
                result[dy:dy+ds, dx:dx+ds] = result[dy:dy+ds, dx:dx+ds] * 0.7
    
    elif effect_name == "gate_weave":
        # Subtle frame displacement
        if motion is not None:
            # PHASE 1: per-clip amplitude + continuous weave, 5 px hard limit
            # (the old per-frame random amplitude reached +-58 px, which is not
            # the "subtle frame displacement" this effect documents).
            _a = 5.0 * float(motion["amp"].get("gate_weave", 1.0))
            _ph = float(motion["phase"].get("gate_weave", 0.0))
            _rt = float(motion["rate"].get("gate_weave", 0.15))
            dx = int(_a * math.sin(t * _rt * 2 * math.pi + _ph))
            dy = int(_a * 0.6 * math.cos(t * _rt * 2 * math.pi * 1.37 + _ph))
        else:
            intensity = rng.uniform(0.01, 0.03)
            dx = int(w * intensity * math.sin(t * 5.0))
            dy = int(h * intensity * math.cos(t * 3.7))
        result = np.roll(result, (dy, dx), axis=(0, 1))
    
    elif effect_name == "vhs_noise":
        # VHS-like noise
        intensity = rng.uniform(0.02, 0.05)
        noise = np.random.RandomState(rng.randint(0, 2**31 - 1)).standard_normal((h, w, 3)).astype(np.float32) * intensity * 255.0
        result = result + noise
    
    elif effect_name == "chromatic_shift":
        # Shift color channels
        shift_r = rng.randint(-4, 4)
        shift_b = rng.randint(-4, 4)
        result[:, :, 0] = np.roll(result[:, :, 0], shift_r, axis=1)
        result[:, :, 2] = np.roll(result[:, :, 2], shift_b, axis=1)
    
    elif effect_name == "speed_ramp":
        # Speed ramp - subtle zoom, CROP-TO-FILL (no black canvas).
        # scale stays in [1.0, 1.0+intensity]: zoom-in only, same pulse.
        # SLOWED (Phase 3C): was sin(t*2.0)
        intensity = _motion_amp(motion, "speed_ramp", 0.02, 0.05, rng)
        scale = 1.0 + intensity * (0.5 + 0.5 * math.sin(t * 0.8))
        from PIL import Image
        big_w = max(w, int(round(w * scale)))
        big_h = max(h, int(round(h * scale)))
        img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        scaled = img.resize((big_w, big_h), Image.LANCZOS)
        cx = (big_w - w) // 2
        cy = (big_h - h) // 2
        result = np.array(scaled.crop((cx, cy, cx + w, cy + h))).astype(np.float32)
    
    elif effect_name == "clean_sharpen":
        # Very subtle sharpen
        from PIL import Image, ImageFilter
        img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        blurred = img.filter(ImageFilter.GaussianBlur(radius=1))
        blur_arr = np.array(blurred).astype(np.float32)
        result = result + (result - blur_arr) * 0.35
    
    elif effect_name == "soft_light_leak":
        # Soft warm light leak
        intensity = rng.uniform(0.03, 0.08)
        angle = rng.uniform(0, math.pi)
        Y, X = np.ogrid[:h, :w]
        diag = X * math.cos(angle) + Y * math.sin(angle)
        leak = np.exp(-np.abs(diag - w * 0.4) / (w * 0.2)) * intensity * 255.0
        warm = np.array([1.0, 0.8, 0.4], dtype=np.float32)
        result = result + leak[..., np.newaxis] * warm
    
    elif effect_name == "lens_flare":
        # Anamorphic-style lens flare
        intensity = rng.uniform(0.02, 0.08)
        Y, X = np.ogrid[:h, :w]
        cx, cy = w / 2, h / 2
        dist = np.sqrt((X - cx)**2 + (Y - cy)**2)
        flare = np.exp(-dist / (w * 0.3)) * intensity * 255.0
        flare_color = np.array([1.0, 0.9, 0.6], dtype=np.float32)
        result = result + flare[..., np.newaxis] * flare_color
    
    elif effect_name == "subtle_bloom":
        # Very subtle bloom
        intensity = rng.uniform(0.02, 0.06)
        from PIL import Image, ImageFilter
        img = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        bloom = img.filter(ImageFilter.GaussianBlur(radius=4))
        bloom_arr = np.array(bloom).astype(np.float32) * intensity
        result = result + bloom_arr
    
    else:
        # ── Lightweight effect library ──────────────────────────────────
        # shine/cinematic_engine/effects/lightweight.py
        # Only reached for effect names the branches above do not handle.
        try:
            from .effects.lightweight import (is_lightweight_effect,
                                              apply_lightweight_effect)
            if is_lightweight_effect(effect_name):
                _lw = apply_lightweight_effect(effect_name, result, t=t,
                                               frame_n=frame_n, rng=rng, cfg=cfg)
                if _lw is not None:
                    return _lw
        except Exception:
            logger.warning("lightweight effect %r failed", effect_name,
                           exc_info=True)

    # Unknown effect — skip silently
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# SEED-BASED DETERMINISM
# ═══════════════════════════════════════════════════════════════════════════════

def make_rng(seed: int) -> random.Random:
    """Create a deterministic RNG from seed."""
    return random.Random(seed)


# ═══════════════════════════════════════════════════════════════════════════════
# INITIALIZATION
# ═══════════════════════════════════════════════════════════════════════════════

def initialize_cinematic_engine():
    """One-time initialization for the cinematic engine."""
    logger.info(f"SHINE Cinematic Engine initialized")
    logger.info(f"  Packs: {len(PACK_REGISTRY)} — {', '.join(list_packs())}")
    logger.info(f"  OpenCV available: {CV2_AVAILABLE}")
    logger.info(f"  Composition modes: {', '.join(CompositionMode.MODES)}")
    logger.info(f"  Safe areas: top={CompositionMode.SAFE_TOP}px, bottom={CompositionMode.SAFE_BOTTOM}px")
    logger.info(f"  Target: 1080x1920 @ 24fps")


# Run initialization on import
initialize_cinematic_engine()
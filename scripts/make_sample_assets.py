#!/usr/bin/env python3
"""Generate the royalty-free sample assets bundled in sample_assets/.

Everything here is procedurally generated (no third-party media):
  backgrounds/*.jpg  — abstract gradient/particle stills
  music/ambient.mp3  — slow synth pad loop
Run:  python scripts/make_sample_assets.py
"""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "sample_assets"


def _noise(w: int, h: int, seed: int, cells: int = 6) -> np.ndarray:
    rng = np.random.default_rng(seed)
    small = rng.random((cells, cells)).astype(np.float32)
    img = Image.fromarray((small * 255).astype(np.uint8)).resize((w, h), Image.Resampling.BICUBIC)
    return np.asarray(img, dtype=np.float32) / 255.0


def make_background(path: Path, seed: int, c1, c2, c3, orbs: int = 14) -> None:
    w, h = 1920, 1080
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = x / w, y / h
    n = _noise(w, h, seed)
    grad = np.clip(0.15 + 0.85 * (u * 0.55 + v * 0.45) + (n - 0.5) * 0.35, 0, 1)
    img = np.zeros((h, w, 3), np.float32)
    for i in range(3):
        img[..., i] = c1[i] * (1 - grad) + c2[i] * grad
    # soft radial glow
    cx, cy = 0.72 - 0.2 * (seed % 3), 0.28 + 0.1 * (seed % 2)
    d = np.sqrt((u - cx) ** 2 + ((v - cy) * h / w) ** 2)
    glow = np.exp(-(d / 0.34) ** 2)
    for i in range(3):
        img[..., i] = img[..., i] + c3[i] * glow * 0.55
    pil = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(pil, "RGBA")
    rng = np.random.default_rng(seed + 100)
    for _ in range(orbs):
        ox, oy = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.uniform(2, 26)
        a = int(rng.uniform(18, 90))
        d.ellipse([ox - r, oy - r, ox + r, oy + r], fill=(245, 220, 140, a))
    pil = pil.filter(ImageFilter.GaussianBlur(1.2))
    path.parent.mkdir(parents=True, exist_ok=True)
    pil.save(path, quality=88)


def make_music(path: Path, seconds: float = 36.0, sr: int = 44100) -> None:
    t = np.linspace(0, seconds, int(sr * seconds), dtype=np.float32)
    chord = [(110.0, 164.81, 220.0), (98.0, 146.83, 196.0)]  # Am / G-ish
    out = np.zeros_like(t)
    seg = seconds / len(chord)
    for i, notes in enumerate(chord):
        env = np.clip(1.0 - np.abs(t - (i + 0.5) * seg) / seg, 0, 1) ** 1.5
        for j, f in enumerate(notes):
            out += np.sin(2 * math.pi * f * t + j) * env * 0.16
    out += 0.06 * np.sin(2 * math.pi * 0.1 * t) * np.sin(2 * math.pi * 55 * t)
    out *= 0.9 / max(1e-6, np.abs(out).max())
    stereo = np.stack([out, np.roll(out, 512)], axis=1).astype(np.float32)
    pcm = (np.clip(stereo, -1, 1) * 32767).astype(np.int16)
    wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    import wave
    with wave.open(wav.name, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", wav.name,
        "-codec:a", "libmp3lame", "-b:a", "128k", str(path),
    ], check=True)


def main() -> int:
    make_background(OUT / "backgrounds" / "bg_01.jpg", 1, (8, 10, 22), (24, 18, 44), (120, 84, 210))
    make_background(OUT / "backgrounds" / "bg_02.jpg", 2, (10, 8, 6), (42, 24, 10), (230, 160, 60))
    make_background(OUT / "backgrounds" / "bg_03.jpg", 3, (4, 14, 16), (12, 36, 40), (80, 200, 190))
    make_music(OUT / "music" / "ambient.mp3")
    print("sample assets written to", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())

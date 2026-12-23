#!/usr/bin/env python3
"""Generate the royalty-free sample assets bundled in sample_assets/.

Everything here is procedurally generated — no third-party media — and deterministic
(same seed -> same bytes, modulo encoder metadata):

  backgrounds/bg_01..07.jpg      still backdrops (7 moods)
  music/ambient|upbeat|chill.mp3 three 36 s loops
  clips/raw/clip_*.mp4           3 vertical 1080x1920 sample clips (~6 s)
  frames/clip_*.jpg              first-frame stills of the clips

Fonts and the demo voice are NOT generated here — see sample_assets/CREDITS.md.

Run:  python scripts/make_sample_assets.py
Requires: ffmpeg on PATH, numpy, Pillow, opencv-python-headless (not needed unless you
add clip renderers that use it)
"""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "sample_assets"


# ── helpers ──────────────────────────────────────────────────────────────────

def _noise(w: int, h: int, seed: int, cells: int = 6) -> np.ndarray:
    rng = np.random.default_rng(seed)
    small = rng.random((cells, cells)).astype(np.float32)
    img = Image.fromarray((small * 255).astype(np.uint8)).resize((w, h), Image.Resampling.BICUBIC)
    return np.asarray(img, dtype=np.float32) / 255.0


def _save_pil(pil: Image.Image, path: Path, quality: int = 88) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pil.save(path, quality=quality)


def _write_mp3(samples: np.ndarray, path: Path, sr: int = 44100) -> None:
    """samples: float32 (n, 2) in [-1, 1]."""
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    with wave.open(tmp.name, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name,
        "-codec:a", "libmp3lame", "-b:a", "128k", str(path),
    ], check=True)
    Path(tmp.name).unlink(missing_ok=True)


def _stereo(mono: np.ndarray, offset: int = 512) -> np.ndarray:
    return np.stack([mono, np.roll(mono, offset)], axis=1).astype(np.float32)


# ── backgrounds ──────────────────────────────────────────────────────────────

def make_background(path: Path, seed: int, c1, c2, c3, orbs: int = 14) -> None:
    """Abstract gradient + radial glow + soft bokeh orbs (1920x1080)."""
    w, h = 1920, 1080
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = x / w, y / h
    n = _noise(w, h, seed)
    grad = np.clip(0.15 + 0.85 * (u * 0.55 + v * 0.45) + (n - 0.5) * 0.35, 0, 1)
    img = np.zeros((h, w, 3), np.float32)
    for i in range(3):
        img[..., i] = c1[i] * (1 - grad) + c2[i] * grad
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
        d.ellipse([ox - r, oy - r, ox + r, oy + r], fill=(245, 220, 140, int(rng.uniform(18, 90))))
    pil = pil.filter(ImageFilter.GaussianBlur(1.2))
    _save_pil(pil, path)


def make_bg_dark_gradient(path: Path) -> None:
    """Near-black cinematic gradient with a subtle horizon glow and stars."""
    w, h = 1920, 1080
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    v = y / h
    img = np.zeros((h, w, 3), np.float32)
    img[..., 0] = 6 + 26 * (1 - v) ** 2
    img[..., 1] = 7 + 30 * (1 - v) ** 2
    img[..., 2] = 12 + 46 * (1 - v) ** 2
    n = _noise(w, h, 41, cells=4)
    img += (n[..., None] - 0.5) * 6.0
    rng = np.random.default_rng(411)
    pil = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(pil, "RGBA")
    for _ in range(160):
        px, py = rng.uniform(0, w), rng.uniform(0, h * 0.75)
        r = rng.uniform(0.5, 1.8)
        d.ellipse([px - r, py - r, px + r, py + r], fill=(230, 235, 255, int(rng.uniform(40, 150))))
    _save_pil(pil, path, quality=90)


def make_bg_warm_neutral(path: Path) -> None:
    """Warm sand/cream backdrop with soft vignette."""
    w, h = 1920, 1080
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = x / w, y / h
    base = np.array([236, 224, 204], np.float32)
    shade = np.array([206, 188, 162], np.float32)
    g = np.clip(0.35 + 0.5 * (u * 0.4 + v * 0.6), 0, 1)
    img = base[None, None, :] * (1 - g[..., None]) + shade[None, None, :] * g[..., None]
    n = _noise(w, h, 53, cells=12)
    img += (n[..., None] - 0.5) * 22.0
    r = np.sqrt((u - 0.5) ** 2 + (v - 0.5) ** 2)
    img *= (1 - 0.28 * np.clip(r * 1.6, 0, 1))[..., None]
    _save_pil(Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)), path, quality=90)


def make_bg_tech_circuit(path: Path) -> None:
    """Dark navy board with glowing circuit traces and nodes."""
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (7, 12, 24))
    d = ImageDraw.Draw(img, "RGBA")
    rng = np.random.default_rng(67)
    for _ in range(46):
        x, y = int(rng.uniform(0, w)), int(rng.uniform(0, h))
        pts = [(x, y)]
        for _seg in range(int(rng.integers(2, 6))):
            step = int(rng.uniform(40, 160))
            if rng.random() < 0.5:
                x = int(np.clip(x + rng.choice([-1, 1]) * step, 0, w))
            else:
                y = int(np.clip(y + rng.choice([-1, 1]) * step, 0, h))
            pts.append((x, y))
        d.line(pts, fill=(46, 190, 255, int(rng.uniform(50, 130))), width=2)
        for px, py in pts:
            r = int(rng.uniform(3, 7))
            d.ellipse([px - r, py - r, px + r, py + r], fill=(120, 225, 255, 170))
    glow = img.filter(ImageFilter.GaussianBlur(6))
    img = Image.blend(img, glow, 0.45)
    _save_pil(img, path, quality=90)


def make_bg_paper_texture(path: Path) -> None:
    """Off-white fibre/paper texture with a faint stain."""
    w, h = 1920, 1080
    rng = np.random.default_rng(79)
    base = 242 + (rng.random((h, w)).astype(np.float32) - 0.5) * 10
    fibre = _noise(w, h, 81, cells=40) - 0.5
    base += fibre * 18
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    stain = np.exp(-(((x / w - 0.72) / 0.28) ** 2 + ((y / h - 0.35) / 0.24) ** 2))
    base -= stain * 10
    rgb = np.stack([base, base * 0.985, base * 0.955], axis=-1)
    _save_pil(Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)), path, quality=90)


# ── music ────────────────────────────────────────────────────────────────────

def make_music(path: Path, seconds: float = 36.0, sr: int = 44100) -> None:
    """Slow ambient synth pad (36 s)."""
    t = np.linspace(0, seconds, int(sr * seconds), dtype=np.float32)
    chords = [(110.0, 164.81, 220.0), (98.0, 146.83, 196.0)]
    out = np.zeros_like(t)
    seg = seconds / len(chords)
    for i, notes in enumerate(chords):
        env = np.clip(1.0 - np.abs(t - (i + 0.5) * seg) / seg, 0, 1) ** 1.5
        for j, f in enumerate(notes):
            out += np.sin(2 * math.pi * f * t + j) * env * 0.16
    out += 0.06 * np.sin(2 * math.pi * 0.1 * t) * np.sin(2 * math.pi * 55 * t)
    out *= 0.9 / max(1e-6, np.abs(out).max())
    _write_mp3(_stereo(out), path, sr)


def make_music_upbeat(path: Path, seconds: float = 36.0, sr: int = 44100) -> None:
    """120 BPM major arpeggio with soft kick + noise hats."""
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float32) / sr
    beat = 0.5  # 120 BPM
    scale = [261.63, 329.63, 392.0, 523.25]  # C major arpeggio
    arp = np.zeros_like(t)
    step = beat / 2
    for k in range(int(seconds / step)):
        f = scale[k % len(scale)]
        start = k * step
        dt = t - start
        env = np.exp(-dt * 9.0) * (dt >= 0)
        arp += np.sin(2 * math.pi * f * dt) * env * 0.22
    kick = np.zeros_like(t)
    for k in range(int(seconds / beat)):
        dt = t - k * beat
        env = np.exp(-dt * 26.0) * (dt >= 0)
        kick += np.sin(2 * math.pi * 58.0 * dt) * env * 0.5
    rng = np.random.default_rng(101)
    hats = np.zeros_like(t)
    for k in range(int(seconds / (beat / 2))):
        dt = t - k * (beat / 2)
        env = np.exp(-dt * 90.0) * (dt >= 0) * (dt < 0.05)
        hats += rng.standard_normal(n).astype(np.float32) * env * 0.05
    mix = arp + kick + hats
    mix *= 0.9 / max(1e-6, np.abs(mix).max())
    _write_mp3(_stereo(mix, 256), path, sr)


def make_music_chill(path: Path, seconds: float = 36.0, sr: int = 44100) -> None:
    """Slow lo-fi pad with gentle plucked notes (80 BPM feel)."""
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float32) / sr
    out = np.zeros_like(t)
    chords = [(130.81, 196.0, 261.63), (110.0, 164.81, 220.0), (146.83, 220.0, 293.66)]
    seg = seconds / len(chords)
    for i, notes in enumerate(chords):
        env = np.clip(1.0 - np.abs(t - (i + 0.5) * seg) / seg, 0, 1) ** 1.2
        for j, f in enumerate(notes):
            out += np.sin(2 * math.pi * f * t + j * 0.7) * env * 0.14
    rng = np.random.default_rng(103)
    step = 60.0 / 80.0
    for k in range(int(seconds / step)):
        if rng.random() < 0.4:
            continue
        start = k * step + rng.uniform(0, 0.05)
        f = float(rng.choice([392.0, 440.0, 523.25, 659.25]))
        dt = t - start
        env = np.where((dt >= 0) & (dt < 1.6), np.exp(-np.clip(dt, 0, None) * 6.5), 0.0)
        out += np.sin(2 * math.pi * f * dt) * env * 0.16
    out *= 0.9 / max(1e-6, np.abs(out).max())
    _write_mp3(_stereo(out, 700), path, sr)


# ── clips (1080x1920, 6 s, 30 fps) + first-frame stills ─────────────────────

CLIP_W, CLIP_H, CLIP_FPS, CLIP_SECONDS = 1080, 1920, 30, 6


def _clip_frame_gradient(i: int, total: int) -> np.ndarray:
    """Animated flowing two-colour gradient."""
    y, x = np.mgrid[0:CLIP_H, 0:CLIP_W].astype(np.float32)
    u, v = x / CLIP_W, y / CLIP_H
    ph = 2 * math.pi * i / total
    w1 = 0.5 + 0.5 * np.sin(2 * math.pi * (u * 0.8 + v * 0.4) + ph)
    w2 = 0.5 + 0.5 * np.sin(2 * math.pi * (v * 0.9 - u * 0.3) + ph * 1.7)
    c1 = np.array([14, 18, 46], np.float32)
    c2 = np.array([196, 84, 26], np.float32)
    c3 = np.array([244, 209, 110], np.float32)
    a = c1[None, None, :] * (1 - w1[..., None]) + c2[None, None, :] * w1[..., None]
    b = c3[None, None, :] * w2[..., None]
    return np.clip(a * 0.82 + b * 0.28, 0, 255).astype(np.uint8)


def _clip_frame_particles(i: int, total: int) -> np.ndarray:
    """Drifting glowing particles on near-black (deterministic per frame)."""
    rng = np.random.default_rng(131)
    base = np.zeros((CLIP_H, CLIP_W, 3), np.float32)
    base[..., 2] = np.linspace(18, 4, CLIP_H)[:, None]
    base[..., 0] = np.linspace(6, 2, CLIP_H)[:, None]
    n_p = 70
    xs = rng.uniform(0, CLIP_W, n_p)
    ys = rng.uniform(0, CLIP_H, n_p)
    rad = rng.uniform(3, 16, n_p)
    spd = rng.uniform(0.4, 1.6, n_p)
    hue = rng.uniform(0, 1, n_p)
    ph = 2 * math.pi * i / total
    for k in range(n_p):
        cx = (xs[k] + math.sin(ph * spd[k] + k) * 40) % CLIP_W
        cy = (ys[k] - i * 1.6 * spd[k]) % CLIP_H
        r = rad[k] * 4.5
        x0, x1 = max(0, int(cx - r)), min(CLIP_W, int(cx + r) + 1)
        y0, y1 = max(0, int(cy - r)), min(CLIP_H, int(cy + r) + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        d2 = (xx - cx) ** 2 + (yy - cy) ** 2
        g = np.exp(-d2 / (2 * (rad[k] * 2.2) ** 2))
        col = np.array([250 * (0.5 + 0.5 * hue[k]), 210, 120 * (1 - 0.5 * hue[k])], np.float32)
        base[y0:y1, x0:x1] += g[..., None] * col[None, None, :] * 0.55
    return np.clip(base, 0, 255).astype(np.uint8)


def _clip_frame_text_card(i: int, total: int) -> np.ndarray:
    """Bold colour blocks with the bundled script font; slow zoom."""
    from PIL import ImageFont

    canvas = Image.new("RGB", (CLIP_W, CLIP_H), (12, 10, 9))
    d = ImageDraw.Draw(canvas)
    ph = i / max(1, total - 1)
    band = int(520 + 220 * math.sin(ph * math.pi))
    d.rectangle([0, CLIP_H // 2 - band // 2, CLIP_W, CLIP_H // 2 + band // 2], fill=(196, 73, 0))
    d.rectangle([0, 0, CLIP_W, 150], fill=(212, 175, 55))
    font_path = OUT / "fonts" / "Montez.ttf"
    try:
        font = ImageFont.truetype(str(font_path), int(220 + 60 * ph))
    except Exception:
        font = ImageFont.load_default()
    text = "SHINE"
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((CLIP_W - tw) / 2, CLIP_H / 2 - th / 2 - 20), text, font=font, fill=(245, 242, 234))
    return np.asarray(canvas, dtype=np.uint8)


def _write_clip(path: Path, frame_fn) -> None:
    total = CLIP_SECONDS * CLIP_FPS
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{CLIP_W}x{CLIP_H}", "-r", str(CLIP_FPS), "-i", "-",
        "-c:v", "libx264", "-preset", "fast", "-crf", "26",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    frames_dir = OUT / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for i in range(total):
        img = frame_fn(i, total)
        proc.stdin.write(img.tobytes())
        if i == CLIP_FPS:  # ~1 s in — representative still
            Image.fromarray(img).save(frames_dir / (path.stem + ".jpg"), quality=88)
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg failed writing {path}")


def make_clips() -> None:
    clips = OUT / "clips" / "raw"
    _write_clip(clips / "clip_gradient.mp4", _clip_frame_gradient)
    _write_clip(clips / "clip_particles.mp4", _clip_frame_particles)
    _write_clip(clips / "clip_text_card.mp4", _clip_frame_text_card)


def main() -> int:
    bg = OUT / "backgrounds"
    make_background(bg / "bg_01.jpg", 1, (8, 10, 22), (24, 18, 44), (120, 84, 210))
    make_background(bg / "bg_02.jpg", 2, (10, 8, 6), (42, 24, 10), (230, 160, 60))
    make_background(bg / "bg_03.jpg", 3, (4, 14, 16), (12, 36, 40), (80, 200, 190))
    make_bg_dark_gradient(bg / "bg_04_dark-gradient.jpg")
    make_bg_warm_neutral(bg / "bg_05_warm-neutral.jpg")
    make_bg_tech_circuit(bg / "bg_06_tech-circuit.jpg")
    make_bg_paper_texture(bg / "bg_07_paper-texture.jpg")

    mu = OUT / "music"
    make_music(mu / "ambient.mp3")
    make_music_upbeat(mu / "upbeat.mp3")
    make_music_chill(mu / "chill.mp3")

    make_clips()
    print("sample assets written to", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())

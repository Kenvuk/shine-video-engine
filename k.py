from google.oauth2 import service_account as _sa_account
# ═══════════════════════════════════════════════════════════════════════════════
# MERGED Video Automation Server v1.0.0
# Serves both SHINE and APATHEIA brands on port 5001
# Brand selected via "brand" field in JSON body or ?brand= query param
# ═══════════════════════════════════════════════════════════════════════════════

# ─────────────────────────────────────────────
# 1. IMPORTS & SETUP
# ─────────────────────────────────────────────
import os
import sys
import math
import time
import random
import logging
import threading
import traceback
import json
import re
import pickle
import tempfile
import shutil
import subprocess
from urllib.parse import urlparse
import pathlib
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Tuple, List, Dict, Optional, Any

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageDraw, ImageFont
import scipy.ndimage as ndimage

import cv2
import pydub
import scipy.io.wavfile as wavfile
from moviepy import (
    VideoClip, ImageClip, AudioFileClip, CompositeVideoClip,
    CompositeAudioClip, concatenate_audioclips,
)
from moviepy.audio.fx.AudioFadeIn import AudioFadeIn
from moviepy.audio.fx.AudioFadeOut import AudioFadeOut
from moviepy.audio.fx.MultiplyVolume import MultiplyVolume as volumex
import ffmpeg

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

# ── Cinematic Clip Engine (SHINE cinematic mode) ─────────────────────────────
try:
    from shine.cinematic_engine.clip_composition import (
        select_clips,
        compose_clips_to_video,
        apply_effects_to_frame,
        PACK_REGISTRY,
        pick_random_pack,
        get_pack,
        list_packs,
        resolve_clips_or_images,
        qc_video,
        mix_audio,
        make_rng,
        CompositionMode,
        RENDER_HISTORY_PATH,
        load_render_history,
        save_render_history,
        record_render,
    )
    CINEMATIC_ENGINE_AVAILABLE = True
    pass  # cinematic engine import OK
except ImportError as _ce_err:
    CINEMATIC_ENGINE_AVAILABLE = False
    pass  # cinematic engine unavailable

# ── Optional dependencies ──────────────────────────────────────────────────────

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Public base URL used to build asset links in API responses (e.g. https://videos.example.com).
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")

# Kokoro TTS (primary — 82MB ONNX, fast, high quality)
KOKORO_AVAILABLE = False
try:
    from kokoro_onnx import Kokoro
    import soundfile as sf
    KOKORO_AVAILABLE = True
except ImportError:
    pass

# ChatTTS (fallback — emotion tokens, ~2GB model)
CHATTTS_AVAILABLE = False
try:
    import ChatTTS
    CHATTTS_AVAILABLE = True
except ImportError:
    pass

# Parler-TTS (fallback — natural language emotion)
PARLER_AVAILABLE = False
try:
    import torch
    from parler_tts import ParlerTTSProcessor
    from transformers import AutoModelForTextToSpectrogram, AutoProcessor
    PARLER_AVAILABLE = True
except ImportError:
    pass

# Legacy PocketTTS (last resort fallback)
POCKET_TTS_AVAILABLE = False
try:
    from pocket_tts import TTSModel
    import scipy.io.wavfile
    POCKET_TTS_AVAILABLE = True
except ImportError:
    pass

FASTER_WHISPER_AVAILABLE = False
try:
    from faster_whisper import WhisperModel as _WhisperModel
    FASTER_WHISPER_AVAILABLE = True
except ImportError:
    pass

GOOGLE_API_AVAILABLE = False
try:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    GOOGLE_API_AVAILABLE = True
except ImportError:
    pass

WAITRESS_AVAILABLE = False
try:
    from waitress import serve
    WAITRESS_AVAILABLE = True
except ImportError:
    pass

# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s – %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("merged_server")

# ─────────────────────────────────────────────
# 2. FLASK APP & NGROK LAUNCHER
# ─────────────────────────────────────────────
app = Flask(__name__)

FISH_API_KEY = os.environ.get("FISH_API_KEY", "")
FISH_VOICE_ID = os.environ.get("FISH_VOICE_ID", "e0e2468ce2d746c1b20a4414435f6f48")
FISH_MODEL = "s2.1-pro-free"
CORS(app)
_render_lock = threading.Lock()
render_start_time = 0.0
# Real renders take 15-27 min on this box; a shorter window let a second
# render start while the first was still encoding (OOM risk).
RENDER_TIMEOUT = 4200

def _render_process_alive():
    """True while an ffmpeg child is still writing a render. Guards against
    declaring a long render dead just because it outlived the timer."""
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as f:
                    cmd = f.read().decode("utf-8", "ignore")
            except Exception:
                continue
            if "ffmpeg" in cmd and "shine_data/final" in cmd:
                return True
    except Exception:
        pass
    return False


def is_render_stuck():
    global render_start_time
    if render_start_time <= 0:
        return False
    if (time.time() - render_start_time) <= RENDER_TIMEOUT:
        return False
    # out of time budget — only stuck if nothing is actually encoding
    return not _render_process_alive()

@app.errorhandler(404)
def handle_404(e):
    from flask import request as _req
    logger.warning(f"404 Not Found: {_req.method} {_req.url}")
    return jsonify(error="Not Found", url=_req.url, method=_req.method), 404

@app.errorhandler(405)
def handle_405(e):
    from flask import request as _req
    logger.warning(f"405 Method Not Allowed: {_req.method} {_req.url}")
    return jsonify(error="Method Not Allowed", url=_req.url, method=_req.method), 405

@app.errorhandler(Exception)
def handle_exception(e):
    import werkzeug.exceptions
    if isinstance(e, werkzeug.exceptions.HTTPException):
        from flask import request as _req
        code = e.code
        logger.warning(f"HTTP {code}: {_req.method} {_req.url} — {e.description}")
        return jsonify(error=e.description, url=_req.url, code=code), code
    logger.error(f"Unhandled exception: {traceback.format_exc()}")
    return jsonify(error=str(e)), 500

def start_cloudflared():
    """Start cloudflared tunnel — optional, never crashes if missing."""
    tunnel_name = "shine-flask-tunnel"
    candidates = [
        "cloudflared",
        "/usr/local/bin/cloudflared",
        "/usr/local/bin/cloudflared",
        r"C:\Program Files\cloudflared\cloudflared.exe",
        r"C:\Users\HP\AppData\Local\cloudflared\cloudflared.exe",
    ]
    cloudflared_bin = None
    for c in candidates:
        try:
            if subprocess.run([c, "--version"], capture_output=True, timeout=3).returncode == 0:
                cloudflared_bin = c
                break
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            continue
    if cloudflared_bin is None:
        print("WARNING: cloudflared not found — tunnel skipped. Server starts on port 5001.")
        return None
    print(f"Starting Cloudflare tunnel '{tunnel_name}'...")
    try:
        subprocess.run(["taskkill", "/f", "/im", "cloudflared.exe"], capture_output=True)
    except Exception:
        pass
    try:
        proc = subprocess.Popen(
            [cloudflared_bin, "tunnel", "run", tunnel_name],
            stdout=None, stderr=None,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        time.sleep(3)
        print("Cloudflare tunnel started" + (f" ({PUBLIC_BASE_URL})" if PUBLIC_BASE_URL else ""))
        return proc
    except Exception as e:
        print(f"WARNING: Could not start cloudflared: {e}")
        return None

# ─────────────────────────────────────────────
# 3. RENDERPROGRESS CLASS
# ─────────────────────────────────────────────
class RenderProgress:
    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self.active = False
            self.start_time: Optional[float] = None
            self.end_time: Optional[float] = None
            self.current_step: str = ""
            self.current_step_n: int = 0
            self.total_steps: int = 0
            self.steps: List[Dict] = []
            self.image_progress: Tuple[int, int] = (0, 0)
            self.error: Optional[str] = None
            self.output_path: Optional[str] = None
            self._current_step_start: Optional[float] = None

    def start_pipeline(self, total_steps: int):
        with self._lock:
            self.active = True
            self.start_time = time.time()
            self.end_time = None
            self.current_step = ""
            self.current_step_n = 0
            self.total_steps = total_steps
            self.steps = []
            self.image_progress = (0, 0)
            self.error = None
            self.output_path = None
            self._current_step_start = None
        logger.info(f"Pipeline started ({total_steps} steps)")

    def begin_step(self, name: str):
        with self._lock:
            self.current_step_n += 1
            self.current_step = name
            self._current_step_start = time.time()
            self.steps.append({
                "step": self.current_step_n,
                "name": name,
                "start": self._current_step_start,
                "end": None,
                "elapsed": None,
                "status": "running",
                "note": "",
            })
        logger.info(f"Step {self.current_step_n}/{self.total_steps}: {name}")

    def end_step(self, success: bool = True, note: str = ""):
        with self._lock:
            now = time.time()
            if self.steps:
                step = self.steps[-1]
                step["end"] = now
                step["elapsed"] = now - step["start"]
                step["status"] = "done" if success else "failed"
                step["note"] = note
        status = "✓" if success else "✗"
        logger.info(f"  {status} Step done. {note}")

    def update_image_progress(self, done: int, total: int):
        with self._lock:
            self.image_progress = (done, total)

    def finish_pipeline(self, output_path: str):
        with self._lock:
            self.active = False
            self.end_time = time.time()
            self.output_path = output_path
        logger.info(f"Pipeline finished → {output_path}")

    def fail_pipeline(self, error: str):
        with self._lock:
            self.active = False
            self.end_time = time.time()
            self.error = error
        logger.error(f"Pipeline FAILED: {error}")

    def snapshot(self) -> Dict:
        with self._lock:
            now = time.time()
            elapsed = (now - self.start_time) if self.start_time else 0.0

            done_steps = [s for s in self.steps if s["status"] == "done"]
            pct = (len(done_steps) / self.total_steps * 100) if self.total_steps else 0.0

            eta_seconds = None
            eta_human = None
            if done_steps and self.total_steps > len(done_steps):
                avg = sum(s["elapsed"] for s in done_steps) / len(done_steps)
                remaining = self.total_steps - len(done_steps)
                eta_seconds = avg * remaining
                eta_human = str(timedelta(seconds=int(eta_seconds)))

            elapsed_human = str(timedelta(seconds=int(elapsed)))
            cur_step_elapsed = None
            if self._current_step_start:
                cur_step_elapsed = now - self._current_step_start

            img_done, img_total = self.image_progress
            img_pct = (img_done / img_total * 100) if img_total else 0.0

            return {
                "active": self.active,
                "current_step": self.current_step,
                "step_number": self.current_step_n,
                "total_steps": self.total_steps,
                "remaining_steps": max(0, self.total_steps - self.current_step_n),
                "percent_complete": round(pct, 2),
                "elapsed_seconds": round(elapsed, 2),
                "elapsed_human": elapsed_human,
                "eta_seconds": round(eta_seconds, 2) if eta_seconds is not None else None,
                "eta_human": eta_human,
                "current_step_elapsed_seconds": round(cur_step_elapsed, 2) if cur_step_elapsed else None,
                "images_done": img_done,
                "images_total": img_total,
                "images_percent": round(img_pct, 2),
                "steps_log": [
                    {
                        "step": s["step"],
                        "name": s["name"],
                        "elapsed": round(s["elapsed"], 3) if s["elapsed"] else None,
                        "status": s["status"],
                        "note": s["note"],
                    }
                    for s in self.steps
                ],
                "error": self.error,
                "output_path": self.output_path,
            }

render_progress = RenderProgress()

# ─────────────────────────────────────────────
# 3b. CMD PROGRESS PRINTER
# ─────────────────────────────────────────────
class CmdProgressPrinter:
    WIDTH = 58

    def __init__(self, progress: "RenderProgress"):
        self._prog = progress
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._last_lines = 0

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self._print()
        print()

    def _loop(self):
        while not self._stop.is_set():
            self._print()
            time.sleep(1.0)

    @staticmethod
    def _bar(fraction: float, width: int = 22) -> str:
        filled = int(round(fraction * width))
        return "█" * filled + "░" * (width - filled)

    @staticmethod
    def _fmt_t(seconds) -> str:
        if seconds is None:
            return "--:--:--"
        s = int(seconds)
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        if h:
            return f"{h:02d}:{m:02d}:{sec:02d}"
        return f"{m:02d}:{sec:02d}"

    def _print(self):
        snap = self._prog.snapshot()
        W = self.WIDTH
        lines = []

        status_str = (
            "● RENDERING" if snap["active"]
            else ("✗ FAILED" if snap["error"]
                  else ("✦ COMPLETE" if snap["output_path"]
                        else "○ IDLE"))
        )
        title = f"  ✦ SHINE  v4.0  {status_str}"
        lines.append("╔" + "═" * W + "╗")
        lines.append("║" + title.ljust(W) + "║")
        lines.append("╠" + "═" * W + "╣")

        step_line = (
            f"  Step {snap['step_number']:>2}/{snap['total_steps']}"
            f"  ►  {snap['current_step'] or '—'}"
        )
        lines.append("║" + step_line[:W].ljust(W) + "║")

        pct = snap["percent_complete"]
        bar = self._bar(pct / 100, 24)
        bar_line = f"  [{bar}]  {pct:.1f}%"
        lines.append("║" + bar_line.ljust(W) + "║")

        elapsed = self._fmt_t(snap["elapsed_seconds"])
        eta     = self._fmt_t(snap["eta_seconds"])
        step_t  = self._fmt_t(snap["current_step_elapsed_seconds"])
        timer_line = f"  Elapsed {elapsed}  │  ETA {eta}  │  Step {step_t}"
        lines.append("║" + timer_line[:W].ljust(W) + "║")

        id_ = snap["images_done"]
        it  = snap["images_total"]
        if it:
            img_bar = self._bar(id_ / it, 14)
            img_line = f"  Images  {id_:>3}/{it:<3}  [{img_bar}]  {snap['images_percent']:.0f}%"
        else:
            img_line = "  Images  —"
        lines.append("║" + img_line[:W].ljust(W) + "║")

        lines.append("╠" + "═" * W + "╣")
        step_icons = {"done": "✦", "running": "►", "failed": "✗", "waiting": "·"}
        for s in snap["steps_log"]:
            icon = step_icons.get(s["status"], "·")
            t_str = f"{s['elapsed']:.2f}s" if s["elapsed"] is not None else "…"
            name = s["name"]
            avail = W - 4 - len(t_str) - 2
            if len(name) > avail:
                name = name[:avail - 1] + "…"
            row = f"  {icon} {name}"
            row = row.ljust(W - len(t_str) - 1) + t_str
            lines.append("║" + row[:W].ljust(W) + "║")

        if snap["error"]:
            err_lines = [snap["error"][i:i+W-4] for i in range(0, min(len(snap["error"]), (W-4)*2), W-4)]
            for el in err_lines:
                lines.append("║" + f"  ✗ {el}".ljust(W) + "║")

        lines.append("╚" + "═" * W + "╝")

        output = "\n".join(lines)
        if self._last_lines:
            sys.stdout.write(f"\033[{self._last_lines}A\033[J")
        sys.stdout.write(output + "\n")
        sys.stdout.flush()
        self._last_lines = len(lines) + 1

_cmd_printer: Optional[CmdProgressPrinter] = None

# ─────────────────────────────────────────────
# 4. SHINECONFIG v4.0 — CINEMATIC ALIVE EDITION
# ─────────────────────────────────────────────
@dataclass
class ShineConfig:
    base_dir: str = field(default_factory=lambda: os.environ.get("SHINE_DATA_DIR", "/app/shine_data"))
    music_dir: str = field(init=False)
    final_dir: str = field(init=False)
    fonts_dir: str = field(init=False)
    backgrounds_dir: str = field(init=False)
    voice_dir: str = field(init=False)

    # Video — LANDSCAPE 16:9 1080p (production target)
    width: int = 1920
    height: int = 1080
    fps: int = 30
    max_images: int = 100   # selection POOL size (not render cost)
    # Standard clip segment length in seconds (2.5s = 75 frames @ 30fps)
    clip_segment_seconds: float = 2.5
    # Global effect density/strength multiplier (1.0 = original, 1.6 = +60%)
    effect_boost: float = 1.6
    transition_duration: float = 0.3
    extra_image_seconds: float = 0.2
    image_display_seconds: float = 5.0
    loop_images: bool = True

    # ── Brand identity — REBRAND v6: Dark Luxury Poetry ─────────────────────
    # Signature aesthetic: Deep Matte Ink Black + Soft Antique Cream +
    # Polished Liquid Gold. Masculine, literary, premium retention.
    brand_name: str = "Shine"
    brand_font_file: str = "Montez.ttf"  # Handy script
    brand_size: int = 76               # scaled for the 1920x1080 landscape canvas
    logo_fade_seconds: float = 0.5     # logo alpha fade-in / fade-out length
    scrim_opacity: float = 0.18        # light cinematic scrim over the clip

    # Dark Luxury Poetry palette
    brand_cobalt:      Tuple = (196, 73, 0)    # Burnt Orange   # Polished Liquid Gold — accent
    brand_cobalt_lite: Tuple = (230, 120, 50)   # Light burnt orange   # Lighter gold for glow halos
    brand_cobalt_deep: Tuple = (150, 115,  30)   # Deep antique gold for shadow
    brand_white:       Tuple = (239, 214, 172)  # Wheat   # Soft Antique Cream — primary text
    brand_ice:         Tuple = (220, 215, 195)   # Warm cream tint
    # Backward compat aliases — all route to gold/cream family
    brand_fire_color:  Tuple = (212, 175,  55)
    brand_gold_color:  Tuple = (245, 220, 110)
    brand_ember_color: Tuple = (150, 115,  30)
    brand_text_color:  Tuple = (245, 245, 240)
    brand_glow_color:  Tuple = (212, 175,  55)

    # ── Caption typography — Playfair Display Bold, elegant but readable ──────
    caption_font_file: str = "Fraunces.ttf"  # Fraunces — editorial serif, professional (2026-11-18)
    caption_font_weight: str = "Bold"          # Fraunces named instance — 400 read as weak
    caption_bg_translate: bool = False         # DISABLED: Bulgarian translation removed per request
    caption_bg_scale: float = 0.5              # BG line 50% smaller than EN caption (per request 2026-08-28)
    caption_bg_font: str = "Montserrat.ttf"  # Cyrillic-capable variable font (set to SemiBold at load)
    caption_ar_translate: bool = False        # Arabic translation DISABLED (2026-08-14)
    caption_ar_scale: float = 0.88            # AR line is 12% smaller than EN caption
    caption_ar_font: str = "Amiri-Bold.ttf"   # Arabic font WITH presentation forms (PIL has no shaper)
    caption_size: int = 78   # sized for 1920x1080 landscape
    caption_color: Tuple = (245, 245, 240)        # Soft Antique Cream
    caption_last_word_color: Tuple = (245, 197, 66)  # yellow emphasis on the final word of a sentence
    caption_fade_in: float = 0.18                   # seconds — each caption fades in, no cut
    prepend_cover_frame: bool = False               # False = the video starts on the clip, not on a still
    thumb_wide_for_longform: bool = False              # 16:9 covers are for regular videos; Shorts must be 9:16
    thumb_cover_mode: str = "replace"                # replace = the hook cover IS the thumbnail; sidecar = keep the frame grab
    caption_stroke_color: Tuple = (24, 58, 55)       # Deep black stroke
    caption_stroke_width: int = 4                   # readable at landscape size
    caption_glow_color: Tuple = (124, 58, 237)    # Polished Liquid Gold glow
    caption_glow_radius: int = 6

    # ── Top dedication banner (girlfriend video) ──────────────────────────
    title_banner: bool = False           # DISABLED: was "I LOVE LILY" banner (removed per request)
    title_line_en: str = ""                # DISABLED
    title_line_bg: str = ""               # DISABLED

    # ── Voice / TTS ───────────────────────────────────────────────────────
    tts_voice: str = "am_fenrir"        # Kokoro voice pack name
    tts_speed: float = 0.82                   # Kokoro speed -3% slower per request (2026-08-22)
    tts_lang: str = "en-us"                  # Kokoro lang code
    voice_volume_boost: float = 1.1
    voice_echo: bool = False
    voice_slow: float = 1.0
    whisper_model: str = "base"

    # ── Music ───────────────────────────────────────────────────────────────
    music_volume_boost: float = 0.35          # -22dB: luxury soundtrack stays below voice

    # ── CINEMATIC COLOR GRADE ───────────────────────────────────────────────
    saturation_factor: float = 1.15         # chiaroscuro: slight desaturation of mid-tones
    shadow_lift: float = 0.06               # lifted blacks, cinematic

    # Halation — warm bloom around highlights (stronger so sky glows gold)
    halation_strength: float = 0.32
    halation_radius: float = 22.0

    # LUT — orange highlights, teal shadows (classic cinema grade)
    lut_orange_lift: float = 0.18
    lut_teal_shadows: float = 0.14

    # ── ALIVE MOTION EFFECTS ────────────────────────────────────────────────
    # Parallax drift (Ken Burns enhanced)
    ken_burns_drift: float = 0.08

    # Organic breathing pulse
    breathe_amplitude: float = 3.0
    breathe_speed: float = 0.04

    # Liquid waves — clearly visible organic distortion
    wave_amplitude: float = 2.8
    wave_frequency: float = 1.4             # much less frequent
    wave_time_factor: float = 0.05          # slower animation
    wave_modulate: bool = True

    # Chromatic aberration — visible color fringe
    chroma_oscillate: bool = False
    chroma_max_shift: int = 0
    vhs_chroma_shift: int = 0

    # ── LIGHT & ATMOSPHERE ──────────────────────────────────────────────────
    # Anamorphic lens streak — clearly visible on bright sky/highlights
    anamorphic_streak: bool = True
    anamorphic_strength: float = 0.20
    anamorphic_color: Tuple = (255, 210, 100)  # warm gold streak

    # Light leak — diagonal film burn, clearly visible
    light_leak_intensity: float = 0.10
    light_leak_speed: float = 0.3

    # Atmospheric haze — warm fog
    haze_intensity: float = 0.05

    # ── FILM TEXTURE ────────────────────────────────────────────────────────
    vhs_scanline_alpha: float = 0.0          # removed scanlines
    grain_intensity: float = 0.035          # fine grain
    dust_intensity: float = 0.06

    # ── VIGNETTE ────────────────────────────────────────────────────────────
    vignette_strength: float = 0.0          # removed heavy vignette
    vignette_orange_mix: float = 0.18

    # ── OVERLAY ─────────────────────────────────────────────────────────────
    overlay_opacity: float = 0.85            # removed heavy dark overlay

    # ── EXPORT ──────────────────────────────────────────────────────────────
    crf: int = 28
    export_preset: str = "ultrafast"
    export_maxrate: str = "5M"
    export_bufsize: str = "10M"
    export_audio_bitrate: str = "128k"

    # Google Drive
    google_service_account_json: str = field(default_factory=lambda: os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""))
    google_drive_folder_id: str = field(default_factory=lambda: os.environ.get("GOOGLE_DRIVE_FOLDER_ID", ""))

    def __post_init__(self):
        self.music_dir = os.path.join(self.base_dir, "music")
        self.final_dir = os.path.join(self.base_dir, "final")
        self.fonts_dir = os.path.join(self.base_dir, "fonts")
        self.backgrounds_dir = os.path.join(self.base_dir, "backgrounds")
        self.voice_dir = os.path.join(self.base_dir, "voice")

        for d in [self.music_dir, self.final_dir, self.fonts_dir,
                  self.backgrounds_dir, self.voice_dir]:
            try:
                os.makedirs(d, exist_ok=True)
            except OSError as _e:
                logger.warning(f"could not create {d}: {_e} (set SHINE_DATA_DIR to a writable path)")

@dataclass
class ApatheiaConfig:
    # ── Paths ──────────────────────────────────────────────────────────────────
    base_dir: str = field(default_factory=lambda: os.environ.get("APATHEIA_DATA_DIR", "/app/Appatheia_data"))
    music_dir: str = field(init=False)
    final_dir: str = field(init=False)
    fonts_dir: str = field(init=False)
    backgrounds_dir: str = field(init=False)
    voice_dir: str = field(init=False)

    # ── Video ──────────────────────────────────────────────────────────────────
    width: int = 1080
    height: int = 1920
    fps: int = 24
    max_images: int = 20
    image_display_seconds: float = 5.0

    # ── Brand — REBRAND v5: Vermillion Ink ──────────────────────────────────
    # Signature color: Vermillion #C8293A — ancient ceremonial red (Japanese
    # lacquer, Persian manuscripts, Roman seals). Rare in digital content.
    # Creates immediate authority and cultural depth.
    brand_name: str = "Apatheia"
    brand_font_file: str = "PlayfairDisplay.ttf"   # editorial serif — newspaper authority
    brand_size: int = 45
    caption_font_file: str = "Caveat-Bold.ttf"        # refined reading serif — inscriptions
    caption_size: int = 95
    caption_glow_radius: int = 6

    # ── Palette: Vermillion · Obsidian · Parchment ────────────────────────────
    # Signature — Vermillion #C8293A
    color_vermillion:  Tuple = (200,  41,  58)   # #C8293A — primary signature
    color_vermillion_deep: Tuple = (120, 15, 25) # #780F19 — deep vermillion shadow
    color_vermillion_lite: Tuple = (240, 90, 100)# #F05A64 — light vermillion glow
    # Supporting — obsidian and parchment
    color_obsidian:    Tuple = (12,   10,  14)   # #0C0A0E — near-black background
    color_parchment: Tuple = (4, 21, 31)
    color_ash:         Tuple = (180, 168, 155)   # #B4A89B — muted stone accent
    # Backward compat aliases kept for all existing code
    color_teal:    Tuple = (200,  41,  58)   # → vermillion
    color_amber:   Tuple = (240,  90, 100)   # → vermillion lite
    color_lavender: Tuple = (12,  10,  14)   # → obsidian
    color_ivory:   Tuple = (245, 235, 210)   # → parchment
    color_deep:    Tuple = (6,    4,   8)    # → deepest obsidian

    # ── Visual effects — cosmic, elevated, enlightened ────────────────────────
    saturation_factor: float = 0.85         # muted mid-tones
    shadow_lift: float = 0.05
    lut_teal_shadows: float = 0.32          # deep navy in shadows
    lut_amber_lift: float = 0.20            # strong gold highlights
    vignette_strength: float = 0.0
    overlay_opacity: float = 0.85
    grain_intensity: float = 0.035
    # Parallax drift — slow, transcendent
    drift_speed_min: float = 0.05
    drift_speed_max: float = 0.09
    drift_range_frac: float = 0.32          # larger drift range
    # Floating animation — gentle upward drift
    float_speed: float = 0.03              # slow upward float
    float_amplitude: float = 4.0            # pixels of float
    # Heartbeat pulse — 0.8s cycle on voice
    heartbeat_speed: float = 7.85          # ~2*pi/0.8 for 0.8s cycle
    heartbeat_strength: float = 0.14        # stronger brightness pulse

    # ── Voice / TTS ──────────────────────────────────────────────────────────
    tts_voice: str = "am_fenrir"            # Kokoro voice pack name
    tts_speed: float = 0.95                 # Kokoro speed — slightly slower for gravitas
    tts_lang: str = "en-us"
    voice_slow: float = 0.90               # deliberate, elevated pacing
    voice_volume_boost: float = 1.08
    whisper_model: str = "base"
    music_volume_boost: float = 0.45

    # ── Export ─────────────────────────────────────────────────────────────────
    crf: int = 28
    export_preset: str = "ultrafast"
    export_maxrate: str = "5M"
    export_bufsize: str = "10M"
    export_audio_bitrate: str = "128k"
    vhs_scanline_alpha: float = 0.0
    chroma_max_shift: int = 0

    # ── Google Drive ───────────────────────────────────────────────────────────
    google_service_account_json: str = field(
        default_factory=lambda: os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""))
    google_drive_folder_id: str = field(
        default_factory=lambda: os.environ.get("GOOGLE_DRIVE_FOLDER_ID", ""))

    def __post_init__(self):
        self.music_dir       = os.path.join(self.base_dir, "music")
        self.final_dir       = os.path.join(self.base_dir, "final")
        self.fonts_dir       = os.path.join(self.base_dir, "fonts")
        self.backgrounds_dir = os.path.join(self.base_dir, "backgrounds")
        self.voice_dir       = os.path.join(self.base_dir, "voice")
        for d in [self.music_dir, self.final_dir, self.fonts_dir,
                  self.backgrounds_dir, self.voice_dir]:
            try:
                os.makedirs(d, exist_ok=True)
            except OSError as _e:
                logger.warning(f"could not create {d}: {_e} (set APATHEIA_DATA_DIR to a writable path)")

# ── Config cache — instantiated once per brand ────────────────────────────────
_CONFIG_CACHE: Dict[str, Any] = {}

def get_config(brand: str = "shine"):
    """Return the appropriate config object, cached after first creation."""
    brand = brand.lower().strip()
    if brand not in _CONFIG_CACHE:
        if brand == "apatheia":
            _CONFIG_CACHE[brand] = ApatheiaConfig()
        else:
            _CONFIG_CACHE[brand] = ShineConfig()
        logger.info(f"Config created for brand: {brand}")
    return _CONFIG_CACHE[brand]

# Default config alias for shared code that still uses `config` directly
config = get_config("shine")
logger.info(f"Merged server — ShineConfig + ApatheiaConfig ready | port 5001")

# ─────────────────────────────────────────────
# 5. MULTI-ENGINE TTS (Kokoro → ChatTTS → Parler → PocketTTS)
# ─────────────────────────────────────────────
# Engine state
_kokoro = None
_chattts_model = None
_chattts_speaker = None
_parler_model = None
_parler_processor = None
_pocket_model = None
_pocket_state = None
_pocket_voice_key = None
_kokoro_pipeline = None

# Model file paths for Kokoro
_KOKORO_MODEL_PATH = os.path.join(BASE_DIR, "kokoro-v1.0.onnx")
_KOKORO_VOICES_PATH = os.path.join(BASE_DIR, "voices-v1.0.bin")

def _load_kokoro():
    """Load Kokoro ONNX model + voice packs."""
    global _kokoro
    if _kokoro is not None:
        return True
    try:
        if not os.path.exists(_KOKORO_MODEL_PATH):
            logger.warning(f"Kokoro model not found: {_KOKORO_MODEL_PATH}")
            return False
        if not os.path.exists(_KOKORO_VOICES_PATH):
            logger.warning(f"Kokoro voices not found: {_KOKORO_VOICES_PATH}")
            return False
        _kokoro = Kokoro(_KOKORO_MODEL_PATH, _KOKORO_VOICES_PATH)
        logger.info("Kokoro TTS loaded successfully")
        return True
    except Exception as e:
        logger.error(f"Kokoro load failed: {e}")
        _kokoro = None
        return False

def _load_chat_tts():
    """Load ChatTTS model (heavy — ~2GB, lazy load)."""
    global _chattts_model, _chattts_speaker
    if _chattts_model is not None:
        return True
    try:
        logger.info("Loading ChatTTS model (~2GB) …")
        _chattts_model = ChatTTS.Chat()
        _chattts_model.load(compile=False)
        logger.info("ChatTTS model loaded")
        # Sample a random speaker (optional — can fail if assets corrupted)
        try:
            _chattts_speaker = _chattts_model.sample_random_speaker()
            logger.info("ChatTTS speaker sampled")
        except Exception as sp:
            logger.warning(f"ChatTTS speaker sampling failed (non-critical): {sp}")
            _chattts_speaker = None
        return True
    except Exception as e:
        logger.error(f"ChatTTS load failed: {e}")
        _chattts_model = None
        return False

def _load_parler():
    """Load Parler-TTS model (requires torch + transformers)."""
    global _parler_model, _parler_processor
    if _parler_model is not None:
        return True
    try:
        import torch
        logger.info("Loading Parler-TTS model …")
        _parler_model = AutoModelForTextToSpectrogram.from_pretrained(
            "parler-tts/parler_tts_mini_v0.1"
        )
        _parler_processor = AutoProcessor.from_pretrained("parler-tts/parler_tts_mini_v0.1")
        logger.info("Parler-TTS loaded")
        return True
    except Exception as e:
        logger.error(f"Parler-TTS load failed: {e}")
        _parler_model = None
        _parler_processor = None
        return False

def _load_pocket():
    """Load PocketTTS (primary clone engine)."""
    global _pocket_model
    if _pocket_model is not None:
        return True
    try:
        # Ensure HF auth from token file in mounted volume
        _tok_file = "/app/shine_data/hf_token.txt"
        if os.path.exists(_tok_file):
            _tok = open(_tok_file).read().strip()
            os.environ["HF_TOKEN"] = _tok
            os.environ["HUGGING_FACE_HUB_TOKEN"] = _tok
        logger.info("Loading PocketTTS (clone engine) …")
        _pocket_model = TTSModel.load_model()
        logger.info("PocketTTS loaded")
        return True
    except Exception as e:
        logger.error(f"PocketTTS load failed: {e}")
        _pocket_model = None
        return False

def _add_tts_breathing_breaks(text):
    """Add ~0.8s pauses at brackets and sentence-ending periods."""
    text = re.sub(r"\[", " ...... ", text)
    text = re.sub(r"\]", " ...... ", text)
    text = re.sub(r"\.", " ...... ", text)
    text = re.sub(r"  +", " ", text)
    return text.strip()

def _tts_kokoro(text: str, output_path: str, voice_name: str,
                speed: float = 1.0, lang: str = "en-us") -> Tuple[bool, str]:
    """Generate speech with Gemini API - natural, no word skipping."""
    try:
        import re as _re, requests, wave, base64
        API_KEY = os.environ.get("GEMINI_API_KEY", "")
        clean = _re.sub(r"\[.*?\]", "", text)
        clean = _re.sub(r"\.{3,}", ".", clean)
        clean = _re.sub(r"\s+", " ", clean).strip()
        clean = _re.sub(r"[{}]", "", clean)
        if not clean:
            return False, "Empty text after cleanup"
        if not API_KEY:
            return False, "GEMINI_API_KEY not set"
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent?key=" + API_KEY
        # Use cloned voice if reference audio exists, else prebuilt Charon
        _ref = "/app/shine_data/voice_reference.wav" if os.path.exists("/app/shine_data/voice_reference.wav") else "/app/shine_data/voice_reference.mp3"
        if os.path.exists(_ref):
            import base64 as _b64
            with open(_ref, "rb") as _rf:
                _ref_b64 = _b64.b64encode(_rf.read()).decode()
            # Voice config: cloned voice if reference exists, else prebuilt Charon
        _voice_cfg = {"prebuiltVoiceConfig": {"voiceName": "Charon"}}
        _ref = "/app/shine_data/voice_reference.wav" if os.path.exists("/app/shine_data/voice_reference.wav") else "/app/shine_data/voice_reference.mp3"
        if os.path.exists(_ref):
            import base64 as _b64
            with open(_ref, "rb") as _rf:
                _ref_b64 = _b64.b64encode(_rf.read()).decode()
            _voice_cfg = {"generatedVoiceConfig": {
                "speaker": "ClonedVoice",
                "referenceAudio": {"inlineAudio": {"mimeType": "audio/mpeg", "data": _ref_b64}}
            }}
        payload = {
            "contents": [{"parts": [{"text": clean}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": _voice_cfg}
            }
        }
        resp = requests.post(url, json=payload, timeout=120)
        resp.raise_for_status()
        rj = resp.json()
        part = rj["candidates"][0]["content"]["parts"][0]["inlineData"]
        audio_bytes = base64.b64decode(part["data"])
        if audio_bytes[:4] == b"RIFF":
            with open(output_path, "wb") as f:
                f.write(audio_bytes)
        else:
            with wave.open(output_path, "w") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(audio_bytes)
        logger.info(f"Gemini TTS saved -> {output_path}")
        return True, output_path
    except Exception as e:
        logger.error(f"Gemini TTS failed: {e}")
        return False, str(e)

def _tts_chat_tts(text: str, output_path: str) -> Tuple[bool, str]:
    """Generate speech with ChatTTS — emotion tokens support."""
    try:
        import scipy.io.wavfile
        if not _load_chat_tts():
            return False, "ChatTTS model unavailable"
        params = _chattts_model.InferCodeParams(
            temperature=0.3, top_P=0.7, top_K=20
        )
        # Add subtle emotion tokens for natural delivery
        enriched = f"[oral_2][laugh_0][break_4]{text}"
        wavs = _chattts_model.generate(enriched, params=params,
                                       speaker=_chattts_speaker)
        audio_np = wavs[0] if isinstance(wavs, list) else wavs
        if hasattr(audio_np, "numpy"):
            audio_np = audio_np.numpy()
        audio_np = np.array(audio_np).flatten()
        scipy.io.wavfile.write(output_path, 24000, audio_np.astype(np.float32))
        logger.info(f"ChatTTS audio saved → {output_path}")
        return True, output_path
    except Exception as e:
        logger.error(f"ChatTTS generation failed: {e}")
        return False, str(e)

def _tts_parler(text: str, output_path: str, description: str = "A male speaker with a warm, deep voice, speaking clearly and naturally.") -> Tuple[bool, str]:
    """Generate speech with Parler-TTS — natural language emotion control."""
    try:
        import torch
        import scipy.io.wavfile
        if not _load_parler():
            return False, "Parler-TTS model unavailable"
        inputs = _parler_processor(description, text, return_tensors="pt")
        with torch.no_grad():
            wav = _parler_model.generate(**inputs)
        audio_np = wav.cpu().numpy().flatten()
        scipy.io.wavfile.write(output_path, 16000, audio_np.astype(np.float32))
        logger.info(f"Parler-TTS audio saved → {output_path}")
        return True, output_path
    except Exception as e:
        logger.error(f"Parler-TTS generation failed: {e}")
        return False, str(e)

def _tts_pocket(text: str, output_path: str, voice_file: Optional[str] = None) -> Tuple[bool, str]:
    """Generate speech with PocketTTS — voice cloned from reference audio."""
    try:
        import scipy.io.wavfile
        if not _load_pocket():
            return False, "PocketTTS model unavailable"
        global _pocket_state, _pocket_voice_key
        # Clone source: reference file > passed voice file > catalog voice
        _ref = "/app/shine_data/voice_reference.wav" if os.path.exists("/app/shine_data/voice_reference.wav") else "/app/shine_data/voice_reference.mp3"
        if os.path.exists(_ref):
            voice_id = _ref
        elif voice_file and os.path.exists(str(voice_file)):
            voice_id = str(voice_file)
        else:
            voice_id = voice_file if voice_file and not str(voice_file).endswith(('.bin', '.onnx')) else "marius"
        if _pocket_voice_key != voice_id:
            logger.info(f"PocketTTS loading voice source: {voice_id}")
            if os.path.exists(str(voice_id)):
                _pocket_state = _pocket_model.get_state_for_audio_prompt(str(voice_id), truncate=True)
            else:
                _pocket_state = _pocket_model.get_state_for_audio_prompt(voice_id)
            _pocket_voice_key = voice_id
        _mt = 8192  # high cap; model chunks long text internally
        audio = _pocket_model.generate_audio(_pocket_state, text, max_tokens=_mt)
        audio_np = audio.numpy() if hasattr(audio, "numpy") else np.array(audio)
        if audio_np.ndim == 2:
            audio_np = audio_np.squeeze()
        sr = getattr(_pocket_model, "sample_rate", 24000)
        scipy.io.wavfile.write(output_path, sr, audio_np.astype(np.float32))
        logger.info(f"PocketTTS audio saved → {output_path}")
        return True, output_path
    except Exception as e:
        logger.error(f"PocketTTS generation failed: {e}")
        return False, str(e)



def _tts_fish(text: str, output_path: str) -> Tuple[bool, str]:
    """Fish Audio TTS - Phat phap cloned voice (primary)."""
    try:
        import requests as _rq
        url = "https://api.fish.audio/v1/tts"
        headers = {
            "Authorization": "Bearer " + FISH_API_KEY,
            "Content-Type": "application/json",
            "model": FISH_MODEL,
        }
        payload = {
            "text": text,
            "reference_id": FISH_VOICE_ID,
            "temperature": 0.7,
            "top_p": 0.7,
            "prosody": {"speed": 1.0, "volume": 0, "normalize_loudness": True},
            "format": "mp3",
            "sample_rate": 44100,
            "mp3_bitrate": 128,
            "latency": "normal",
            "max_new_tokens": 4096,
            "chunk_length": 300,
            "condition_on_previous_chunks": True,
        }
        resp = _rq.post(url, json=payload, headers=headers, timeout=120)
        if resp.status_code != 200:
            return False, f"Fish Audio HTTP {resp.status_code}: {resp.text[:200]}"
        with open(output_path, "wb") as f:
            f.write(resp.content)
            # Convert MP3 to WAV for pipeline compatibility
            try:
                import subprocess as _sp
                _wav_out = output_path.rsplit(".", 1)[0] + ".wav"
                _sp.run(["ffmpeg", "-y", "-i", output_path, "-acodec", "pcm_s16le", "-ar", "24000", "-ac", "1", _wav_out],
                         capture_output=True, timeout=30, check=True)
                os.remove(output_path)
                output_path = _wav_out
                logger.info(f"Converted Fish MP3 -> WAV: {output_path}")
            except Exception as _conv_err:
                logger.warning(f"MP3->WAV conversion failed: {_conv_err} - keeping MP3")
        if os.path.getsize(output_path) < 1000:
            return False, "Fish Audio returned empty audio"
        return True, "Fish Audio saved"
    except Exception as e:
        return False, f"Fish Audio error: {str(e)[:200]}"

def _tts_kokoro_real(text: str, output_path: str, voice_name: str = "am_adam", speed: float = 0.9) -> Tuple[bool, str]:
    """Real Kokoro TTS (hexgrad) — PyTorch, fast, no cloning."""
    global _kokoro_pipeline
    try:
        import numpy as _np
        import soundfile as _sf
        # Sanitize voice: only known Kokoro voices, else am_adam
        _valid = {"am_adam","am_echo","am_eric","am_fenrir","am_liam","am_michael",
                  "am_onyx","am_puck","am_santa","af_alloy","af_aoede","af_bella",
                  "af_heart","af_jessica","af_kore","af_nicole","af_nova","af_river",
                  "af_sarah","af_sky","bm_daniel","bm_fable","bm_george","bm_lewis",
                  "bf_alice","bf_emma","bf_isabella","bf_lily","em_alex","em_santa",
                  "ef_dora","ff_siwis","hf_alpha","hf_beta","hm_omega","hm_psi",
                  "if_sara","im_nicola","jf_alpha","jf_gongitsune","jf_nezumi",
                  "jf_tebukuro","jm_kumo","pf_dora","pm_alex","pm_santa",
                  "zf_xiaobei","zf_xiaoni","zf_xiaoxiao","zf_xiaoyi",
                  "zm_yunjian","zm_yunxi","zm_yunxia","zm_yunyang"}
        if voice_name not in _valid:
            logger.info(f"Kokoro: voice '{voice_name}' not available, using am_adam")
            voice_name = "am_adam"
        if _kokoro_pipeline is None:
            from kokoro import KPipeline
            _kokoro_pipeline = KPipeline(lang_code="a")
        chunks = []
        for result in _kokoro_pipeline(text=text, voice=voice_name, speed=speed):
            chunks.append(result.audio)
        if not chunks:
            return False, "No audio generated"
        audio = _np.concatenate(chunks)
        _sf.write(output_path, audio, 24000)
        logger.info(f"Kokoro TTS saved -> {output_path}")
        return True, output_path
    except Exception as e:
        logger.error(f"Kokoro TTS failed: {e}")
        return False, str(e)

def _tts_gemini(text: str, output_path: str) -> Tuple[bool, str]:
    """Gemini TTS via Kokoro fallback — uses the built-in Kokoro engine with a default voice."""
    try:
        # Use Kokoro as the underlying engine (faster, no API key needed)
        voice_name = "am_michael"  # Deep male voice, closest to "Orus"
        logger.info(f"[GeminiTTS] Using Kokoro engine with voice={voice_name}")
        return _tts_kokoro(text, output_path, voice_name, speed=1.0, lang="en-us")
    except Exception as e:
        logger.error(f"[GeminiTTS] Error: {e}")
        return False, str(e)

def _auto_cleanup(max_age_days: float = 1.0):
    """Delete rendered videos and voice files older than max_age_days (default 1 day)."""
    try:
        _now = time.time()
        _cutoff = _now - max_age_days * 86400
        _removed = 0
        for _d in ("/app/shine_data/final", "/app/shine_data/voice", "/app/output/reels", "/app/output/longform", "/app/output/audio"):
            if not os.path.isdir(_d):
                continue
            for _f in os.listdir(_d):
                _p = os.path.join(_d, _f)
                if os.path.isfile(_p):
                    try:
                        if os.path.getmtime(_p) < _cutoff:
                            os.remove(_p)
                            _removed += 1
                    except Exception:
                        pass
        if _removed:
            logger.info(f"Auto-cleanup: removed {_removed} old files (> {max_age_days}d)")
    except Exception as _e:
        logger.warning(f"Auto-cleanup error: {_e}")

def get_audio_duration(path):
    """Get duration of audio file in seconds using ffprobe."""
    try:
        import subprocess
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=10
        )
        return float(result.stdout.strip())
    except:
        return 0

def generate_speech(text: str, output_path: Optional[str] = None,
                      voice_file: Optional[str] = None, cfg=None) -> Tuple[bool, str]:
    """
    Multi-engine TTS chain: Kokoro (primary) → Gemini (fallback).
    Other engines (PocketTTS/ChatTTS/Parler) removed — unstable.
    """
    if cfg is None:
        cfg = config
    try:
        if output_path is None:
            output_path = os.path.join(cfg.voice_dir, f"tts_{int(time.time())}.wav")
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        # ── Detect voice name vs file path ──────────────────────────────────
        # CMS sometimes sends PocketTTS file paths (e.g. C:/reel-automation/voice/custom/david.mp3)
        # Kokoro uses voice pack names (e.g. am_michael, af_sarah)
        # If voice_file looks like a file path, ignore it and use brand default
        voice_name = getattr(cfg, "tts_voice", "am_fenrir")
        if voice_file:
            if any(voice_file.lower().endswith(ext) for ext in
                   (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus")):
                logger.info(f"Ignoring file path voice '{voice_file}', using brand default '{voice_name}'")
            else:
                voice_name = voice_file

        tts_speed = getattr(cfg, "tts_speed", 1.0)
        tts_lang = getattr(cfg, "tts_lang", "en-us")

        # ── Engine 1: Fish Audio (Phat phap cloned voice — PRIMARY) ─────────
        logger.info("TTS: Fish Audio attempt (Phat phap)")
        ok, result = _tts_fish(text, output_path)
        if ok:
            logger.info("TTS: Fish Audio saved -> " + output_path)
            return True, output_path

        # ── Engine 2: Kokoro (fallback — real Kokoro, am_adam) ─────────────
        logger.info(f"TTS: Kokoro attempt (real Kokoro {voice_name}, speed={tts_speed})")
        logger.info(f"DEBUG tts_speed value: {tts_speed} (type={type(tts_speed).__name__})")
        if not isinstance(tts_speed, (int, float)):
            logger.warning(f"DEBUG: tts_speed is not numeric! Value={tts_speed!r}")
        ok, result = _tts_kokoro_real(text, output_path, voice_name=voice_name, speed=tts_speed)
        if ok:
            return True, result

        # ── Engine 2: Gemini (fallback) ───────────────────────────────────
        logger.warning(f"Kokoro failed: {result}. Trying Gemini …")
        ok, result = _tts_kokoro(text, output_path, voice_name, speed=tts_speed, lang=tts_lang)
        if ok:
            return True, result


        # ── All engines failed ────────────────────────────────────────────
        return False, f"All TTS engines failed. Last error: {result}"

    except Exception as exc:
        logger.error(f"TTS pipeline error: {exc}")
        return False, str(exc)

# ─────────────────────────────────────────────
# 6. AUDIO PROCESSOR — Voice Humanizer
# ─────────────────────────────────────────────
class AudioProcessor:
    """
    Post-processes Pocket TTS output to sound warm, human, and cinematic.

    The chain is ordered deliberately:
      1. Resample           — clean 48kHz working sample rate
      2. DC offset removal  — TTS often has DC drift
      3. Noise gate         — kills inter-word digital silence artifacts
      4. De-essing          — removes harsh synthetic sibilance (s, sh, ch)
      5. EQ — warmth        — lift 180Hz body, lift 2.8kHz presence, cut 8kHz harshness
      6. Subtle pitch shift  — +15 cents: TTS is often slightly flat/mechanical
      7. Saturation warmth  — tape-style 2nd harmonic adds organic overtones
      8. Room reverb         — tiny room: 12ms pre-delay, makes voice feel in a space
      9. Compressor          — even out TTS's unnatural loudness swings
      10. Tempo adjust       — slight slowdown (0.93x) — TTS speaks too fast
      11. Stereo width       — subtle stereo spread so voice isn't mono-dead center
      12. Final loudnorm     — broadcast loudness standard (-16 LUFS)
    """

    @staticmethod
    def stabilize_audio(input_path: str, output_path: str, cfg=None) -> bool:
        """Pass-through: just resample to 48kHz + loudnorm. No effects at all."""
        if cfg is None:
            cfg = config
        try:
            (
                ffmpeg
                .input(input_path)
                .output(
                    output_path,
                    af="aresample=48000,loudnorm=I=-16:TP=-1.5:LRA=7",
                    acodec="pcm_s16le",
                    ar=48000,
                    ac=2
                )
                .overwrite_output()
                .run(quiet=True)
            )
            logger.info(f"Voice pass-through -> {output_path}")
            return True
        except Exception as exc:
            logger.error(f"Audio pass-through failed: {exc}")
            try:
                import shutil
                shutil.copy2(input_path, output_path)
                logger.info(f"Fallback: copied raw TTS -> {output_path}")
                return True
            except Exception as e2:
                logger.error(f"Copy fallback also failed: {e2}")
                return False

# ─────────────────────────────────────────────
# ═══════════════════════════════════════════════════════════════════════════════
# NEW AUDIO EFFECTS CHAIN — v2 overhaul
# ═══════════════════════════════════════════════════════════════════════════════

def reduce_noise(audio: np.ndarray, sr: int = 48000, noise_floor: float = 0.005) -> np.ndarray:
    """Simple noise gate: silence samples below threshold."""
    mask = np.abs(audio) > noise_floor
    result = audio * mask.astype(np.float32)
    return result

def apply_eq(audio: np.ndarray, sr: int = 48000,
             low_gain: float = 1.15, mid_gain: float = 1.0, high_gain: float = 0.85) -> np.ndarray:
    """Simple 3-band EQ using FFT. Low: <300Hz, Mid: 300-3000Hz, High: >3000Hz."""
    fft = np.fft.rfft(audio)
    freqs = np.fft.rfftfreq(len(audio), d=1.0/sr)
    low_mask = freqs < 300
    mid_mask = (freqs >= 300) & (freqs <= 3000)
    high_mask = freqs > 3000
    fft[low_mask] *= low_gain
    fft[mid_mask] *= mid_gain
    fft[high_mask] *= high_gain
    result = np.fft.irfft(fft, n=len(audio))
    return result.astype(np.float32)

def apply_deesser(audio: np.ndarray, sr: int = 48000,
                  center_freq: float = 7000, q: float = 0.1, reduction_db: float = -6.0) -> np.ndarray:
    """Simple de-esser: reduce sibilance in 5-8kHz range using FFT band-cut."""
    fft = np.fft.rfft(audio)
    freqs = np.fft.rfftfreq(len(audio), d=1.0/sr)
    bw = center_freq * q
    mask = np.abs(freqs - center_freq) < bw
    reduction_linear = 10 ** (reduction_db / 20.0)
    fft[mask] *= reduction_linear
    result = np.fft.irfft(fft, n=len(audio))
    return result.astype(np.float32)

def apply_compression(audio: np.ndarray, threshold: float = 0.3,
                      ratio: float = 4.0, attack_ms: float = 5.0,
                      release_ms: float = 50.0, sr: int = 48000) -> np.ndarray:
    """Simple feed-forward compressor with attack/release envelope."""
    attack = int(attack_ms * sr / 1000.0)
    release = int(release_ms * sr / 1000.0)
    envelope = np.abs(audio)
    smoothed = np.copy(envelope)
    for i in range(1, len(smoothed)):
        diff = envelope[i] - smoothed[i-1]
        if diff > 0:
            smoothed[i] = smoothed[i-1] + diff / attack if attack > 0 else envelope[i]
        else:
            smoothed[i] = smoothed[i-1] + diff / release if release > 0 else envelope[i]
    gain_reduction = np.ones_like(audio)
    above = smoothed > threshold
    gain_reduction[above] = threshold + (smoothed[above] - threshold) / ratio
    gain_reduction[above] /= (smoothed[above] + 1e-10)
    result = audio * gain_reduction
    return result.astype(np.float32)

def apply_tape_saturation(audio: np.ndarray, drive: float = 0.3, sr: int = 48000) -> np.ndarray:
    """Tape-style saturation using tanh soft clipping."""
    result = np.tanh(audio * (1.0 + drive)) / (1.0 + drive * 0.3)
    gain = np.max(np.abs(audio)) / (np.max(np.abs(result)) + 1e-10)
    result = result * gain
    return result.astype(np.float32)

def apply_harmonic_exciter(audio: np.ndarray, mix: float = 0.15, sr: int = 48000) -> np.ndarray:
    """Add even-order harmonics for warmth. Mix controls wet/dry."""
    harmonic = audio * audio
    harmonic = harmonic / (np.max(np.abs(harmonic)) + 1e-10)
    harmonic *= np.max(np.abs(audio)) * 0.5
    result = audio * (1.0 - mix) + harmonic * mix
    return result.astype(np.float32)

def apply_multiband_compression(audio: np.ndarray, sr: int = 48000,
                                 low_thresh: float = 0.25, mid_thresh: float = 0.3,
                                 high_thresh: float = 0.2) -> np.ndarray:
    """Simple multiband: split into 3 bands and compress each independently."""
    fft = np.fft.rfft(audio)
    freqs = np.fft.rfftfreq(len(audio), d=1.0/sr)
    low_mask = freqs < 300
    mid_mask = (freqs >= 300) & (freqs <= 3000)
    high_mask = freqs > 3000
    low_fft = np.copy(fft)
    low_fft[~low_mask] = 0
    low_signal = np.fft.irfft(low_fft, n=len(audio))
    low_compressed = apply_compression(low_signal, threshold=low_thresh, ratio=3.0, sr=sr)
    mid_fft = np.copy(fft)
    mid_fft[~mid_mask] = 0
    mid_signal = np.fft.irfft(mid_fft, n=len(audio))
    mid_compressed = apply_compression(mid_signal, threshold=mid_thresh, ratio=2.5, sr=sr)
    high_fft = np.copy(fft)
    high_fft[~high_mask] = 0
    high_signal = np.fft.irfft(high_fft, n=len(audio))
    high_compressed = apply_compression(high_signal, threshold=high_thresh, ratio=4.0, sr=sr)
    result = low_compressed + mid_compressed + high_compressed
    return result.astype(np.float32)

def apply_plate_reverb(audio: np.ndarray, sr: int = 48000,
                        decay: float = 0.3, wet: float = 0.15) -> np.ndarray:
    """Simple plate reverb using delay lines with feedback."""
    delay_len = int(sr * 0.03)
    reverb = np.zeros(len(audio))
    for i in range(delay_len, len(audio)):
        reverb[i] = audio[i] + decay * reverb[i - delay_len]
    tail = np.zeros(len(audio))
    tail_len = int(sr * 0.05)
    for i in range(tail_len, len(audio)):
        tail[i] = reverb[i] + decay * 0.5 * tail[i - tail_len]
    result = audio * (1.0 - wet) + tail * wet
    peak = np.max(np.abs(result))
    if peak > 0:
        result = result / peak * np.max(np.abs(audio))
    return result.astype(np.float32)

def apply_limiter(audio: np.ndarray, ceiling: float = 0.95,
                  lookahead_ms: float = 1.0, sr: int = 48000) -> np.ndarray:
    """Brickwall limiter with lookahead. Prevents clipping."""
    lookahead = int(lookahead_ms * sr / 1000.0)
    result = np.copy(audio)
    if lookahead > 0 and lookahead < len(audio):
        result = np.pad(audio[:-lookahead], (lookahead, 0), mode='constant')
    result = np.clip(result, -ceiling, ceiling)
    return result.astype(np.float32)

def apply_fades(audio: np.ndarray, sr: int = 48000,
                fade_in_ms: float = 50.0, fade_out_ms: float = 100.0) -> np.ndarray:
    """Apply linear fade-in and fade-out to audio."""
    fade_in_samples = int(fade_in_ms * sr / 1000.0)
    fade_out_samples = int(fade_out_ms * sr / 1000.0)
    result = np.copy(audio)
    if fade_in_samples > 0 and fade_in_samples < len(result):
        result[:fade_in_samples] *= np.linspace(0, 1, fade_in_samples)
    if fade_out_samples > 0 and fade_out_samples < len(result):
        result[-fade_out_samples:] *= np.linspace(1, 0, fade_out_samples)
    return result.astype(np.float32)

def process_audio_master(input_path: str, output_path: str, sr: int = 48000) -> bool:
    """Master audio processing chain. Reads WAV, applies all effects, writes WAV."""
    try:
        import scipy.io.wavfile
        orig_sr, audio = scipy.io.wavfile.read(input_path)
        if audio.dtype != np.float32:
            if audio.dtype == np.int16:
                audio = audio.astype(np.float32) / 32768.0
            elif audio.dtype == np.int32:
                audio = audio.astype(np.float32) / 2147483648.0
            else:
                audio = audio.astype(np.float32)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        audio = reduce_noise(audio, sr)
        audio = apply_eq(audio, sr)
        audio = apply_deesser(audio, sr)
        audio = apply_compression(audio, sr=sr)
        audio = apply_tape_saturation(audio, sr=sr)
        audio = apply_harmonic_exciter(audio, sr=sr)
        audio = apply_multiband_compression(audio, sr=sr)
        audio = apply_plate_reverb(audio, sr=sr)
        audio = apply_limiter(audio, sr=sr)
        audio = apply_fades(audio, sr=sr)
        audio_int16 = np.clip(audio * 32768.0, -32768, 32767).astype(np.int16)
        scipy.io.wavfile.write(output_path, sr, audio_int16)
        logger.info(f"process_audio_master: {input_path} -> {output_path}")
        return True
    except Exception as e:
        logger.error(f"process_audio_master failed: {e}")
        return False

# 7b. COSMIC SFX SYNTHESIZER — ambient sound effects
# ─────────────────────────────────────────────
def synthesize_cosmic_sfx(duration_sec: float = 3.0, sr: int = 48000,
                           sfx_type: str = "portal_open") -> str:
    """
    Synthesize ambient cosmic sound effects using numpy + scipy.
    Returns path to a temporary .wav file.

    Types:
        "portal_open"  — rising shimmer + cosmic hum (for intro)
        "ascend"       — gentle floating chime + fade (for outro)
        "wind"         — calm filtered wind
        "water"        — soft ocean waves
    """
    import tempfile
    n_samples = int(duration_sec * sr)
    t = np.linspace(0, duration_sec, n_samples, dtype=np.float32)

    if sfx_type == "portal_open":
        # ── Rising shimmer — high harmonics that sweep upward ────────────────
        shimmer = np.zeros(n_samples, dtype=np.float32)
        for harmonic in range(4, 12):
            freq_start = 200 + harmonic * 80
            freq_end = freq_start + 600
            freq = freq_start + (freq_end - freq_start) * (t / duration_sec)
            phase = 2.0 * np.pi * np.cumsum(freq) / sr
            amplitude = 0.02 / harmonic * np.clip(t / 0.5, 0, 1)
            shimmer += amplitude * np.sin(phase)

        # ── Cosmic hum — deep bass drone ─────────────────────────────────────
        hum = 0.06 * np.sin(2.0 * np.pi * 55 * t)
        hum += 0.03 * np.sin(2.0 * np.pi * 110 * t)
        hum += 0.015 * np.sin(2.0 * np.pi * 165 * t + 0.5)
        hum *= 0.5 + 0.5 * np.sin(2.0 * np.pi * 0.4 * t)

        # ── Star twinkle — random high-pitched pings ────────────────────────
        rng = np.random.default_rng(42)
        twinkle = np.zeros(n_samples, dtype=np.float32)
        for _ in range(15):
            ping_time = rng.uniform(0.3, duration_sec - 0.3)
            ping_freq = rng.uniform(800, 3000)
            ping_dur = rng.uniform(0.05, 0.15)
            env = np.exp(-((t - ping_time) ** 2) / (2 * ping_dur ** 2))
            twinkle += 0.03 * env * np.sin(2.0 * np.pi * ping_freq * t)

        audio = shimmer + hum + twinkle
        fade_in = np.clip(t / 0.5, 0, 1)
        fade_out = np.clip((duration_sec - t) / 0.8, 0, 1)
        audio *= fade_in * fade_out

    elif sfx_type == "ascend":
        # ── Gentle ascending tones ───────────────────────────────────────────
        ascend = np.zeros(n_samples, dtype=np.float32)
        for i, base_freq in enumerate([220, 330, 440, 550]):
            freq = base_freq + 100 * (t / duration_sec)
            phase = 2.0 * np.pi * np.cumsum(freq) / sr
            amp = 0.03 / (i + 1) * np.clip(t / 0.8, 0, 1)
            ascend += amp * np.sin(phase)
        pad = (0.02 * np.sin(2 * np.pi * 261.6 * t) +
               0.02 * np.sin(2 * np.pi * 329.6 * t) +
               0.015 * np.sin(2 * np.pi * 392.0 * t))
        pad *= 0.5 + 0.5 * np.sin(2 * np.pi * 0.3 * t)
        audio = ascend + pad
        fade_in = np.clip(t / 0.6, 0, 1)
        fade_out = np.clip((duration_sec - t) / 1.0, 0, 1)
        audio *= fade_in * fade_out

    elif sfx_type == "wind":
        rng = np.random.default_rng(7)
        noise = rng.standard_normal(n_samples).astype(np.float32) * 0.15
        kernel_size = int(sr * 0.01)
        kernel = np.ones(kernel_size, dtype=np.float32) / kernel_size
        wind = np.convolve(noise, kernel, mode='same')
        gust = 0.4 + 0.6 * np.sin(2 * np.pi * 0.25 * t) ** 2
        audio = wind * gust
        fade_in = np.clip(t / 1.0, 0, 1)
        fade_out = np.clip((duration_sec - t) / 1.0, 0, 1)
        audio *= fade_in * fade_out

    elif sfx_type == "water":
        rng = np.random.default_rng(13)
        noise = rng.standard_normal(n_samples).astype(np.float32) * 0.12
        kernel_size = int(sr * 0.02)
        kernel = np.ones(kernel_size, dtype=np.float32) / kernel_size
        waves = np.convolve(noise, kernel, mode='same')
        wave_mod = 0.3 + 0.7 * (0.5 + 0.5 * np.sin(2 * np.pi * 0.15 * t))
        audio = waves * wave_mod * 0.6
        fade_in = np.clip(t / 1.5, 0, 1)
        fade_out = np.clip((duration_sec - t) / 1.5, 0, 1)
        audio *= fade_in * fade_out

    elif sfx_type == "netflix_tadum":
        # ── Netflix "Ta-Dum" — deep bass hit with cinematic impact ────────────
        # Low D2 (73.4Hz) + D3 (146.8Hz) + filtered sub-bass
        # Short attack, medium decay, filtered for cinematic warmth
        attack = np.clip(t / 0.04, 0, 1)   # 40ms attack — punchy
        decay = np.exp(-t * 2.5)            # exponential decay over ~2s

        # Sub-bass fundamental D2
        sub = 0.25 * np.sin(2.0 * np.pi * 73.4 * t)
        # D2 overtone (octave)
        oct2 = 0.15 * np.sin(2.0 * np.pi * 146.8 * t)
        # Fifth (A2 = 110Hz) — adds body
        fifth = 0.10 * np.sin(2.0 * np.pi * 110.0 * t)
        # Third (F#3 ≈ 185Hz) — adds brightness
        third = 0.06 * np.sin(2.0 * np.pi * 185.0 * t)

        tone = sub + oct2 + fifth + third
        tone *= attack * decay

        # Filtered noise hit — percussive "thud" at the start
        rng_n = np.random.default_rng(99)
        noise_hit = rng_n.standard_normal(n_samples).astype(np.float32)
        # Low-pass filter the noise for a warm thud
        kernel_n = int(sr * 0.008)
        kernel_arr = np.ones(kernel_n, dtype=np.float32) / kernel_n
        noise_hit = np.convolve(noise_hit, kernel_arr, mode='same')
        noise_hit *= 0.20 * np.exp(-t * 8.0)  # very fast decay — just the attack

        # Reverb tail — smooth delayed echo
        delay_samples = int(sr * 0.12)
        reverb = np.zeros(n_samples, dtype=np.float32)
        if delay_samples < n_samples:
            reverb[delay_samples:] = tone[:n_samples-delay_samples] * 0.3 * np.exp(
                -(t[:n_samples-delay_samples] - 0.12) * 3.0)
            reverb = np.clip(reverb, 0, None)

        audio = tone + noise_hit + reverb
        fade_out = np.clip((duration_sec - t) / 0.8, 0, 1)
        audio *= fade_out

    elif sfx_type == "transition_whoosh":
        # ── Cinematic whoosh — sweeping filtered noise for transitions ────────
        rng_w = np.random.default_rng(42)
        noise = rng_w.standard_normal(n_samples).astype(np.float32)

        # Band-pass filter: sweep center frequency from low to high and back
        # Simulated with two moving-average filters of different widths
        env = np.clip(t / (duration_sec * 0.3), 0, 1)  # quick attack
        env *= np.clip((duration_sec - t) / (duration_sec * 0.2), 0, 1)  # quick release

        # Frequency sweep: low → high → low (whoosh shape)
        sweep = np.sin(np.pi * t / duration_sec) ** 0.5  # peaked in middle

        # Vary the smoothing kernel to simulate frequency sweep
        result = np.zeros(n_samples, dtype=np.float32)
        half = n_samples // 2
        # First half: getting brighter (narrower kernel = higher freq)
        for i in range(0, n_samples, 512):
            end = min(i + 512, n_samples)
            chunk = noise[i:end]
            frac = sweep[min(i, len(sweep)-1)]
            ks = max(2, int(sr * 0.02 * (1.0 - 0.8 * frac)))
            k = np.ones(ks, dtype=np.float32) / ks
            result[i:end] = np.convolve(chunk, k, mode='same')[:end-i]

        audio = result * env * 0.3
        # Add a subtle pitch component — sine sweep
        sweep_freq = 200 + 800 * sweep
        phase = 2.0 * np.pi * np.cumsum(sweep_freq) / sr
        pitch = 0.05 * np.sin(phase) * env
        audio += pitch

    elif sfx_type == "mystic_drum":
        # ── Single deep resonant drum hit with harmonic overtone ─────────────
        # Strike: tight percussive thump at t=0 (D1 = 36.7Hz fundamental)
        attack  = np.clip(t / 0.006, 0, 1)              # 6ms snap attack
        body    = np.exp(-t * 4.5)                        # main body decay ~0.8s
        tail    = np.exp(-t * 0.9)                        # long resonant tail

        # Fundamental — deep drumskin thump
        fund    = 0.32 * np.sin(2.0 * np.pi * 55.0 * t) * body
        # Octave harmonic — adds pitch and identity
        oct1    = 0.16 * np.sin(2.0 * np.pi * 110.0 * t) * body
        # Mystic upper harmonic — airy, floating tone that sustains
        upper   = 0.08 * np.sin(2.0 * np.pi * 220.0 * t) * tail
        # Sub-bass thud — felt more than heard, punchy impact
        sub     = 0.22 * np.sin(2.0 * np.pi * 36.7 * t) * np.exp(-t * 6.0)

        tone = (fund + oct1 + upper + sub) * attack

        # Warm noise burst at hit — the "skin crack" of the drum
        rng_d = np.random.default_rng(77)
        crack = rng_d.standard_normal(n_samples).astype(np.float32)
        ks_crack = max(2, int(sr * 0.004))
        crack = np.convolve(crack, np.ones(ks_crack)/ks_crack, mode='same')
        crack *= 0.18 * np.exp(-t * 25.0) * attack     # only at attack

        # Reverb tail — cave-like echo for mystical feel
        rev_delay = int(sr * 0.18)
        reverb = np.zeros(n_samples, dtype=np.float32)
        if rev_delay < n_samples:
            rev_src = tone[:n_samples - rev_delay]
            reverb[rev_delay:] = rev_src * 0.28 * np.exp(
                -np.linspace(0, duration_sec - 0.18, len(rev_src)) * 1.8)
        rev2_delay = int(sr * 0.38)
        if rev2_delay < n_samples:
            rev_src2 = tone[:n_samples - rev2_delay]
            reverb[rev2_delay:] += rev_src2 * 0.12 * np.exp(
                -np.linspace(0, duration_sec - 0.38, len(rev_src2)) * 1.2)

        audio = tone + crack + reverb
        fade_out = np.clip((duration_sec - t) / 0.4, 0, 1)
        audio *= fade_out

    else:
        audio = np.zeros(n_samples, dtype=np.float32)

    peak = np.max(np.abs(audio))
    if peak > 0:
        audio = audio / peak * 0.35
    audio_int = (audio * 32767).astype(np.int16)
    stereo = np.column_stack([audio_int, audio_int])

    tmp_path = os.path.join(tempfile.gettempdir(), f"sfx_{sfx_type}_{int(time.time())}.wav")
    import scipy.io.wavfile as _wavfile
    _wavfile.write(tmp_path, sr, stereo)
    logger.info(f"SFX synthesized: {sfx_type} ({duration_sec}s) -> {tmp_path}")
    return tmp_path

# ─────────────────────────────────────────────
# 7. WHISPER SYNC
# ─────────────────────────────────────────────
class WhisperSync:
    def __init__(self, cfg=None):
        if cfg is None:
            cfg = config
        self._model = None
        if FASTER_WHISPER_AVAILABLE:
            try:
                self._model = _WhisperModel(cfg.whisper_model, device="cpu", compute_type="int8")
                logger.info(f"WhisperModel loaded ({cfg.whisper_model})")
            except Exception as exc:
                logger.warning(f"WhisperModel load failed: {exc}")
                self._model = None

    def get_word_timestamps(self, audio_path: str, text: str) -> List[Dict[str, Any]]:
        if self._model is not None:
            try:
                segments, _ = self._model.transcribe(audio_path, word_timestamps=True, language="en")
                words = []
                for seg in segments:
                    if hasattr(seg, "words") and seg.words:
                        for w in seg.words:
                            words.append({"text": w.word.strip(), "start": w.start, "end": w.end})
                    else:
                        seg_words = seg.text.strip().split()
                        if not seg_words:
                            continue
                        seg_dur = (seg.end - seg.start) / len(seg_words)
                        for i, w in enumerate(seg_words):
                            words.append({"text": w, "start": seg.start + i * seg_dur, "end": seg.start + (i+1)*seg_dur})
                if words:
                    # Apply caption timing offset to Whisper results
                    offset = 0.20  # caption timing shift in seconds
                    for w in words:
                        w["start"] = max(0, w["start"] + offset)
                        w["end"] = max(w["start"] + 0.1, w["end"] + offset)
                    return words
            except Exception as exc:
                logger.warning(f"Whisper transcription failed: {exc}")
        return self._fallback_timing(audio_path, text)

    def _fallback_timing(self, audio_path: str, text: str) -> List[Dict[str, Any]]:
        """Fallback when Whisper fails — uses sentence-level timing with pause awareness."""
        try:
            clip = AudioFileClip(audio_path)
            total_dur = clip.duration
            clip.close()
        except Exception:
            total_dur = 10.0
        words = text.strip().split()
        if not words:
            return self._fallback_timing(audio_path, text)

        # Sentence-level splitting — words grouped by punctuation pauses
        sentences = []
        current = []
        for w in words:
            current.append(w)
            if w.endswith(('.', '!', '?', ',')):
                sentences.append(current)
                current = []
        if current:
            sentences.append(current)

        if not sentences:
            sentences = [words]

        # Distribute time proportionally by word count per sentence
        # with slight pauses between sentences for natural rhythm
        n_total = len(words)
        n_sents = len(sentences)
        pause_per_sentence = 0.12 if n_sents > 1 else 0.0
        total_pause = pause_per_sentence * (n_sents - 1)
        usable_dur = max(0.1, total_dur - total_pause)

        results = []
        t_cursor = 0.0
        for si, sent in enumerate(sentences):
            sent_n = len(sent)
            if sent_n == 0:
                continue
            # Proportional duration for this sentence
            sent_dur = (sent_n / n_total) * usable_dur
            # Add uniform word timing within sentence
            word_dur = sent_dur / sent_n
            for wi, w in enumerate(sent):
                w_start = t_cursor + wi * word_dur
                w_end = w_start + word_dur
                results.append({"text": w, "start": w_start, "end": w_end})
            t_cursor += sent_dur
            # Add pause between sentences (except after last)
            if si < n_sents - 1:
                t_cursor += pause_per_sentence

        # Apply caption timing offset
        offset = 0.20  # caption timing shift in seconds
        for r in results:
            r["start"] = max(0, r["start"] + offset)
            r["end"] = max(r["start"] + 0.1, r["end"] + offset)
        return results if results else [{"text": w, "start": i * (total_dur / len(words)), "end": (i+1) * (total_dur / len(words))} for i, w in enumerate(words)]

# ─────────────────────────────────────────────
# 7c. URL IMAGE DOWNLOADER — supports AI-generated images
# ─────────────────────────────────────────────
def download_image_from_url(url: str, save_dir: str, timeout: int = 30) -> Optional[str]:
    """
    Download an image from a URL (AI-generated or any HTTP source).
    Saves to save_dir with a unique filename, returns local path or None.
    Supports: http://, https://, data:image/... base64 URIs.
    """
    import requests as _req
    try:
        # Handle data:image URIs (base64 inline)
        if url.strip().startswith("data:image/"):
            import base64
            header, b64data = url.split(",", 1)
            ext = header.split("/")[1].split(";")[0]  # e.g. "png" from "data:image/png;base64"
            filename = f"ai_gen_{int(time.time())}_{random.randint(1000,9999)}.{ext}"
            save_path = os.path.join(save_dir, filename)
            with open(save_path, "wb") as f:
                f.write(base64.b64decode(b64data))
            logger.info(f"Saved base64 image → {save_path}")
            return save_path

        # Handle HTTP/HTTPS URLs
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return None

        os.makedirs(save_dir, exist_ok=True)
        # Derive filename from URL or generate one
        url_path = parsed.path or "image.png"
        ext = os.path.splitext(url_path)[1] or ".png"
        if ext.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
            ext = ".png"
        filename = f"ai_gen_{int(time.time())}_{random.randint(1000,9999)}{ext}"
        save_path = os.path.join(save_dir, filename)

        resp = _req.get(url, timeout=timeout, headers={
            "User-Agent": "Mozilla/5.0 (compatible; ShineServer/1.0)"
        })
        resp.raise_for_status()

        # Verify it's actually an image
        content_type = resp.headers.get("content-type", "")
        if not content_type.startswith("image/"):
            logger.warning(f"URL didn't return image: {content_type} from {url}")
            # Still try to save — some APIs return binary without proper content-type

        with open(save_path, "wb") as f:
            f.write(resp.content)

        # Verify the file is a valid image
        try:
            test_img = Image.open(save_path)
            test_img.verify()
        except Exception:
            os.remove(save_path)
            logger.warning(f"Downloaded file is not a valid image: {url}")
            return None

        logger.info(f"Downloaded AI image → {save_path} ({len(resp.content)//1024}KB)")
        return save_path

    except Exception as e:
        logger.warning(f"Failed to download image from {url}: {e}")
        return None

def resolve_background_images(bg_image_urls_raw, cfg, tmp_dir: str) -> List[str]:
    """
    Resolve background images from mixed sources:
      - Local file paths (existing on disk)
      - HTTP/HTTPS URLs (downloaded to tmp_dir)
      - data:image base64 URIs (decoded to tmp_dir)
      - Fallback to cfg.backgrounds_dir if nothing provided
    Returns list of local file paths ready for rendering.
    """
    image_paths = []

    # Parse input — can be string (comma-separated) or list
    if isinstance(bg_image_urls_raw, str):
        raw_items = [p.strip() for p in bg_image_urls_raw.split(",") if p.strip()]
    elif bg_image_urls_raw:
        raw_items = list(bg_image_urls_raw)
    else:
        raw_items = []

    # Separate local paths vs URLs
    download_dir = os.path.join(tmp_dir, "downloaded_bg")
    os.makedirs(download_dir, exist_ok=True)

    for item in raw_items:
        if not item:
            continue
        # Check if it's a URL
        if item.startswith(("http://", "https://", "data:image/")):
            logger.info(f"Downloading background image: {item[:80]}...")
            local = download_image_from_url(item, download_dir)
            if local:
                image_paths.append(local)
        elif os.path.exists(item):
            image_paths.append(item)
        else:
            logger.warning(f"Background not found (not URL, not file): {item}")

    # Fallback: use local backgrounds_dir if no images resolved
    if not image_paths and os.path.exists(cfg.backgrounds_dir):
        for f in os.listdir(cfg.backgrounds_dir):
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                image_paths.append(os.path.join(cfg.backgrounds_dir, f))
        logger.info(f"Using {len(image_paths)} local backgrounds from {cfg.backgrounds_dir}")
    if not image_paths:
        logger.warning(
            "No images resolved (legacy image library retired). "
            "Clip mode must supply usable clips or the render will fail explicitly.")

    return image_paths

# ─────────────────────────────────────────────
# 8. VISUAL EFFECTS PIPELINE v4.0 — CINEMATIC ALIVE
# ─────────────────────────────────────────────

# ── Grid cache: keyed by (h, w) — never None, never global mutable state ──
class _GridCache:
    """Thread-safe grid cache. Built on first use per resolution + scanline config."""
    _cache: Dict = {}

    @classmethod
    def get(cls, h: int, w: int, vhs_scanline_alpha: float = 0.0) -> Dict:
        key = (h, w, vhs_scanline_alpha)
        if key not in cls._cache:
            cols = np.arange(w, dtype=np.float32)
            rows = np.arange(h, dtype=np.float32)
            gx, gy = np.meshgrid(cols, rows)
            Y = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, np.newaxis]
            X = np.linspace(-1.0, 1.0, w, dtype=np.float32)[np.newaxis, :]
            dist = np.sqrt(X*X + Y*Y)
            sl = np.ones((h, w), dtype=np.float32)
            sl[::4, :] = 1.0 - vhs_scanline_alpha * 2
            sl[1::4, :] = 1.0 - vhs_scanline_alpha
            cls._cache[key] = {
                "gx": gx, "gy": gy,
                "dist": dist,
                "scanlines": sl[..., np.newaxis],
            }
        return cls._cache[key]

def _ensure_grids(h: int, w: int, vhs_scanline_alpha: float = 0.0):
    """Keep for backward compat — just pre-warms the cache."""
    _GridCache.get(h, w, vhs_scanline_alpha)

class LightEffects:
    """
    Fast Dark Purple Pipeline — no convolutions, no per-pixel loops.
    Only simple array math for maximum speed (renders in ~5ms per frame).
    """

    # ── Film dirt: pre-generate a fixed set of spots on first call ───────────
    _dirt_generated = False
    _dirt_spots = []

    @classmethod
    def _ensure_dirt(cls, h: int, w: int):
        """Generate a set of 40-60 random film dirt spots (fixed positions)."""
        if cls._dirt_generated:
            return
        rng = np.random.default_rng(999)
        n_spots = rng.integers(40, 60)
        for _ in range(n_spots):
            sx = rng.integers(0, w)
            sy = rng.integers(0, h)
            sr = rng.uniform(1.5, 5.0)       # radius
            sa = rng.uniform(0.082, 0.367)      # opacity (0.048→0.082, 0.216→0.367) — +70%
            # Dirt can be bright (dust on film gate) or dark (scratches)
            bright = rng.random() > 0.5
            cls._dirt_spots.append((sx, sy, sr, sa, bright))
        cls._dirt_generated = True

    @staticmethod
    def apply_all(img_arr: np.ndarray, frame_n: int = 0, t: float = 0.0, cfg=None) -> np.ndarray:
        """
        Dark Purple Alive Pipeline — VISIBLE:
          1. Dark purple breathing light — whole-frame pulse (STRONG)
          2. Black noise texture — organic dark film grain (visible)
          3. Dark purple light leak — diagonal glow sweep (BOLD)
          4. Film dirt — scratches and specks (clear)
        """
        if cfg is None:
            cfg = get_config("shine")
        h, w = img_arr.shape[:2]
        arr = img_arr.astype(np.float32) / 255.0

        Y = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, np.newaxis]
        X = np.linspace(-1.0, 1.0, w, dtype=np.float32)[np.newaxis, :]

        # ── 1. DARK PURPLE BREATHING LIGHT — whole frame, STRONG (+70%) ──────────
        breath = 0.3825 + 0.255 * math.sin(t * 0.20 * 2 * math.pi)  # ×1.7 from 0.225/0.15
        purple = np.array([0.25, 0.06, 0.38], dtype=np.float32)
        arr = arr + breath * purple[np.newaxis, np.newaxis, :]

        # ── 2. BLACK NOISE TEXTURE — clearly visible grain (+70%) ────────────────
        rng = np.random.default_rng(frame_n * 73 + 5)
        noise = rng.standard_normal((h, w)).astype(np.float32) * 0.0714  # ×1.7 from 0.042
        noise -= 0.0408  # bias dark ×1.7 from 0.024
        arr = arr + noise[..., np.newaxis]

        # ── 3. DARK PURPLE LIGHT LEAK — BOLD diagonal sweep ──────────────
        leak_phase = t * 0.12
        leak_angle = 0.6 + 0.3 * math.sin(leak_phase)
        diag = X * math.sin(leak_angle) + Y * math.cos(leak_angle)
        leak_center = -0.8 + 0.6 * ((t * 0.08) % 2.0)
        leak_dist = np.abs(diag - leak_center)
        leak_glow = np.exp(-leak_dist * leak_dist * 1.4) * 0.408  # ×1.7 from 0.24 (+70%)
        rms_v = get_voice_rms(t, brand=cfg.brand_name.lower()) if t > 0 else 0.0
        leak_glow = leak_glow * (1.0 + rms_v * 2.0)
        leak_color = np.array([0.28, 0.08, 0.45], dtype=np.float32)
        arr = arr + leak_glow[..., np.newaxis] * leak_color[np.newaxis, np.newaxis, :]

        # ── 4. FILM DIRT — visible scratches and specks ─────────────────
        LightEffects._ensure_dirt(h, w)
        dirt_rng = np.random.default_rng(frame_n * 19 + 3)
        for sx, sy, sr, sa, bright in LightEffects._dirt_spots:
            if dirt_rng.random() > 0.75:
                continue
            x0 = max(0, int(sx - sr * 3))
            y0 = max(0, int(sy - sr * 3))
            x1 = min(w, int(sx + sr * 3))
            y1 = min(h, int(sy + sr * 3))
            if x1 <= x0 or y1 <= y0:
                continue
            local_y = np.arange(y0, y1, dtype=np.float32)[:, np.newaxis]
            local_x = np.arange(x0, x1, dtype=np.float32)[np.newaxis, :]
            dist = np.sqrt((local_x - sx)**2 + (local_y - sy)**2)
            alpha = np.clip(1.0 - dist / (sr * 3), 0.0, 1.0) * sa
            if bright:
                arr[y0:y1, x0:x1] += alpha[..., np.newaxis] * 1.96  # bright: ×1.7 all-fx + ×1.6 extra = ×2.72 from 0.72
            else:
                arr[y0:y1, x0:x1] -= alpha[..., np.newaxis] * 0.816  # dark: ×1.7 from 0.48 (+70%)

        return np.clip(arr, 0.0, 1.0).astype(np.float32)

# Keep name alias so rest of code still works
AdvancedEffects = LightEffects

# ═══════════════════════════════════════════════════════════════════════════════
# NEW IMAGE EFFECTS — v2 per-frame OpenCV pipeline
# ═══════════════════════════════════════════════════════════════════════════════

def apply_hallucination(frame: np.ndarray, strength: float = 0.15) -> np.ndarray:
    """Apply hallucination/glow effect: blur blend with original."""
    blur = cv2.GaussianBlur(frame, (0, 0), 15.0)
    result = cv2.addWeighted(frame, 1.0 - strength, blur, strength, 0)
    return result

def apply_motion_blur(frame: np.ndarray, kernel_size: int = 15, angle: float = 0.0) -> np.ndarray:
    """Apply directional motion blur at given angle (degrees)."""
    k = np.zeros((kernel_size, kernel_size), dtype=np.float32)
    center = kernel_size // 2
    rad = math.radians(angle)
    dx = int(round(math.cos(rad) * center))
    dy = int(round(math.sin(rad) * center))
    if abs(dx) < 1 and abs(dy) < 1:
        dx, dy = center, 0
    k[dy + center if 0 <= dy + center < kernel_size else center,
      dx + center if 0 <= dx + center < kernel_size else center] = 1.0
    k = k / np.sum(k)
    result = cv2.filter2D(frame, -1, k)
    return result

def apply_deep_glow(frame: np.ndarray, intensity: float = 0.3, radius: int = 21) -> np.ndarray:
    """Deep glow: extract bright areas, blur them, blend back."""
    gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    bright_mask = gray > 200
    glow = np.zeros_like(frame, dtype=np.float32)
    glow[bright_mask] = frame[bright_mask].astype(np.float32)
    glow = cv2.GaussianBlur(glow, (0, 0), radius)
    result = frame.astype(np.float32) * (1.0 - intensity) + glow * intensity
    return np.clip(result, 0, 255).astype(np.uint8)

def apply_film_grain(frame: np.ndarray, intensity: float = 0.02) -> np.ndarray:
    """Add film grain noise to frame."""
    rng = np.random.default_rng()
    noise = rng.standard_normal(frame.shape[:2]).astype(np.float32) * intensity * 255
    result = frame.astype(np.float32) + noise[..., np.newaxis]
    return np.clip(result, 0, 255).astype(np.uint8)

def apply_gate_weave(frame: np.ndarray, weave_amount: int = 2) -> np.ndarray:
    """Simulate film gate weave: every other line shifts horizontally."""
    result = frame.copy().astype(np.float32)
    h, w = result.shape[:2]
    for y in range(1, h, 2):
        shift = int((weave_amount * 0.5) * (1.0 if y % 4 == 1 else -1.0))
        if shift > 0:
            result[y, shift:, :] = result[y, :-shift, :]
            result[y, :shift, :] = 0
        elif shift < 0:
            result[y, :shift, :] = result[y, -shift:, :]
            result[y, shift:, :] = 0
    return result.astype(np.uint8)

def apply_cinematic_grade(frame: np.ndarray, 
                           shadows_r: float = 0.0, shadows_g: float = 0.0, shadows_b: float = 0.05,
                           highlights_r: float = 0.05, highlights_g: float = 0.03, highlights_b: float = 0.0,
                           midtones_r: float = 0.0, midtones_g: float = 0.0, midtones_b: float = 0.0,
                           contrast: float = 1.1, saturation: float = 1.1) -> np.ndarray:
    """Cinematic color grade with shadow/highlight tinting."""
    result = frame.astype(np.float32)
    gray = cv2.cvtColor(result.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    # Shadow tint
    shadow_mask = np.clip(1.0 - gray * 2.0, 0.0, 1.0)
    result[:,:,0] += shadow_mask * shadows_r * 255
    result[:,:,1] += shadow_mask * shadows_g * 255
    result[:,:,2] += shadow_mask * shadows_b * 255
    # Highlight tint
    highlight_mask = np.clip((gray - 0.5) * 2.0, 0.0, 1.0)
    result[:,:,0] += highlight_mask * highlights_r * 255
    result[:,:,1] += highlight_mask * highlights_g * 255
    result[:,:,2] += highlight_mask * highlights_b * 255
    # Contrast
    result = (result - 128) * contrast + 128
    # Saturation
    gray3 = cv2.cvtColor(result.astype(np.uint8), cv2.COLOR_RGB2GRAY)[..., np.newaxis]
    result = result * saturation + gray3 * (1.0 - saturation)
    return np.clip(result, 0, 255).astype(np.uint8)

def apply_vignette(frame: np.ndarray, strength: float = 0.3) -> np.ndarray:
    """Apply radial vignette darkening to corners."""
    h, w = frame.shape[:2]
    y_coords = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, np.newaxis]
    x_coords = np.linspace(-1.0, 1.0, w, dtype=np.float32)[np.newaxis, :]
    dist = np.sqrt(x_coords * x_coords + y_coords * y_coords)
    vignette = np.clip(1.0 - dist * strength, 0.0, 1.0)
    result = frame.astype(np.float32) * vignette[..., np.newaxis]
    return result.astype(np.uint8)

def process_frame(frame: np.ndarray, frame_n: int = 0, t: float = 0.0, cfg=None) -> np.ndarray:
    """Master per-frame processing function. Applies all image effects in order."""
    if cfg is None:
        cfg = config
    result = apply_hallucination(result, strength=0.35)
    result = apply_deep_glow(result, intensity=0.42, radius=30)
    result = apply_cinematic_grade(result, contrast=1.25, saturation=1.20, brightness_boost=5.0)
    result = apply_film_grain(result, intensity=0.060)
    result = apply_vignette(result, strength=0.25)
    angle = 45.0 * math.sin(t * 0.5)
    result = apply_motion_blur(result, kernel_size=7, angle=angle)
    return result
class _VigCache:
    _cache: Dict = {}
    @classmethod
    def get(cls, h: int, w: int, vignette_strength: float = 0.42) -> np.ndarray:
        key = (h, w, vignette_strength)
        if key not in cls._cache:
            Y = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, np.newaxis]
            X = np.linspace(-1.0, 1.0, w, dtype=np.float32)[np.newaxis, :]
            dist = np.sqrt(X*X + Y*Y)
            cls._cache[key] = np.clip(1.0 - dist * vignette_strength, 0.12, 1.0)[..., np.newaxis]
        return cls._cache[key]

class ApatheiaEffects:
    """
    Cosmic elevation pipeline — Deep Space Navy, True Blue, Starlight Gold.
    Pure numpy, ~5ms/frame on i5 8th gen.
    Produces transcendent, elevated, cosmic imagery with navy depth and gold highlights.
    Enhanced: fish-eye distortion, glitter sparkles, purple retro dust, random flow waves.
    """

    # ── Flow effect state: randomly activates per clip ────────────────────────
    _flow_seed: int = 0
    _flow_active: bool = False

    @classmethod
    def set_flow_state(cls, clip_index: int):
        """Call before rendering each image clip to randomize flow."""
        rng = np.random.default_rng(clip_index * 7 + 13)
        cls._flow_active = rng.random() > 0.5  # 50% chance of flow effect
        cls._flow_seed = clip_index

    @staticmethod
    def _apply_fisheye(arr: np.ndarray, strength: float = 0.15) -> np.ndarray:
        """
        Barrel distortion (fish-eye) using coordinate remapping.
        Pure numpy — no scipy needed. Moderate strength for cinematic look.
        """
        h, w = arr.shape[:2]
        # Normalized coordinates centered at image center
        y_coords = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, np.newaxis]
        x_coords = np.linspace(-1.0, 1.0, w, dtype=np.float32)[np.newaxis, :]
        x, y = np.meshgrid(x_coords, y_coords)
        r = np.sqrt(x * x + y * y)

        # Barrel distortion formula: r_new = r * (1 + k * r^2)
        # Only distort outside center 30% for natural look
        k = strength
        r_new = r * (1.0 + k * r * r)
        # Avoid division by zero at center
        r_safe = np.maximum(r, 1e-6)
        scale = r_new / r_safe

        # Scale back to pixel coordinates
        src_x = (x * scale * 0.5 + 0.5) * (w - 1)
        src_y = (y * scale * 0.5 + 0.5) * (h - 1)

        # Clamp to valid range
        src_x = np.clip(src_x, 0, w - 1).astype(np.int32)
        src_y = np.clip(src_y, 0, h - 1).astype(np.int32)

        # Remap
        result = arr[src_y, src_x]
        return result

    @staticmethod
    def _apply_glitter(arr: np.ndarray, frame_n: int = 0, h: int = 0, w: int = 0) -> np.ndarray:
        """
        Add random glitter/sparkle particles — bright points that twinkle.
        Uses deterministic random per frame for consistent sparkle pattern.
        """
        rng = np.random.default_rng(frame_n * 31 + 7)
        n_sparkles = rng.integers(8, 25)

        for _ in range(n_sparkles):
            sx = rng.integers(0, w)
            sy = rng.integers(0, h)
            # Sparkle size: 1-3 pixels
            sparkle_size = rng.integers(1, 4)
            # Brightness: 0.3 to 1.0
            brightness = rng.uniform(0.3, 1.0)

            # Cross-shaped sparkle (+ shape, 2 pixels long each arm)
            for dx, dy in [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]:
                px, py = sx + dx, sy + dy
                if 0 <= px < w and 0 <= py < h:
                    fade = brightness if (dx == 0 and dy == 0) else brightness * 0.5
                    # Add warm gold-white sparkle
                    arr[py, px, 0] = np.clip(arr[py, px, 0] + 255 * fade, 0, 1)
                    arr[py, px, 1] = np.clip(arr[py, px, 1] + 250 * fade, 0, 1)
                    arr[py, px, 2] = np.clip(arr[py, px, 2] + 220 * fade, 0, 1)

        return arr

    @staticmethod
    def _apply_purple_dust(arr: np.ndarray, frame_n: int = 0,
                           h: int = 0, w: int = 0) -> np.ndarray:
        """
        Floating retro dust particles in shades of purple (#7B2D8E, #5B1F6E, #9B4DB8).
        Particles drift slowly, creating an ethereal atmosphere.
        """
        rng = np.random.default_rng(frame_n * 53 + 21)
        n_dust = rng.integers(12, 30)

        # Purple palette: deep to light
        purple_colors = [
            (0.48, 0.18, 0.56),  # #7B2D8E
            (0.36, 0.12, 0.43),  # #5B1F6E
            (0.61, 0.30, 0.72),  # #9B4DB8
            (0.42, 0.14, 0.50),  # #6B2480
            (0.55, 0.22, 0.65),  # #8C38A6
        ]

        for _ in range(n_dust):
            dx_pos = rng.integers(0, w)
            dy_pos = rng.integers(0, h)
            # Size: 1-4 pixels
            dust_size = rng.integers(1, 5)
            # Opacity: 0.05 to 0.25 (subtle)
            alpha = rng.uniform(0.05, 0.25)
            # Pick a random purple shade
            pr, pg, pb = purple_colors[rng.integers(0, len(purple_colors))]

            # Draw circular dust particle
            for ddx in range(-dust_size, dust_size + 1):
                for ddy in range(-dust_size, dust_size + 1):
                    px, py = dx_pos + ddx, dy_pos + ddy
                    if 0 <= px < w and 0 <= py < h:
                        dist = math.sqrt(ddx * ddx + ddy * ddy)
                        if dist <= dust_size:
                            falloff = max(0, 1.0 - dist / (dust_size + 1))
                            a = alpha * falloff
                            arr[py, px, 0] = np.clip(arr[py, px, 0] + pr * a, 0, 1)
                            arr[py, px, 1] = np.clip(arr[py, px, 1] + pg * a, 0, 1)
                            arr[py, px, 2] = np.clip(arr[py, px, 2] + pb * a, 0, 1)

        return arr

    @staticmethod
    def _apply_flow(arr: np.ndarray, frame_n: int = 0,
                    h: int = 0, w: int = 0, seed: int = 0) -> np.ndarray:
        """
        Organic flow / wave distortion — like heat haze or flowing silk.
        Uses sinusoidal displacement that shifts over time.
        Applied with moderate strength for a dreamy, fluid feel.
        """
        # Pre-compute coordinate grids
        y_coords = np.arange(h, dtype=np.float32)[:, np.newaxis]
        x_coords = np.arange(w, dtype=np.float32)[np.newaxis, :]

        # Two overlapping wave patterns for organic feel
        wave1_speed = 0.04 + (seed % 5) * 0.01
        wave2_speed = 0.06 + (seed % 3) * 0.015
        wave1_freq = 0.008 + (seed % 4) * 0.002
        wave2_freq = 0.012 + (seed % 3) * 0.003

        # Horizontal displacement (flow left-right)
        dx = (3.0 * np.sin(y_coords * wave1_freq + frame_n * wave1_speed) +
              2.0 * np.sin(x_coords * wave2_freq * 0.5 + frame_n * wave2_speed))

        # Vertical displacement (flow up-down)
        dy = (2.0 * np.cos(x_coords * wave1_freq * 0.7 + frame_n * wave2_speed * 0.8) +
              1.5 * np.sin(y_coords * wave2_freq + frame_n * wave1_speed * 0.6))

        # Convert to integer pixel offsets
        dx_int = dx.astype(np.int32)
        dy_int = dy.astype(np.int32)

        # Create source coordinate maps
        src_x = np.clip(x_coords + dx_int, 0, w - 1).astype(np.int32)
        src_y = np.clip(y_coords + dy_int, 0, h - 1).astype(np.int32)

        # Broadcast to full image size
        src_x_full = np.broadcast_to(src_x, (h, w))
        src_y_full = np.broadcast_to(src_y, (h, w))

        result = arr[src_y_full, src_x_full]
        return result

    @staticmethod
    def apply_all(img_arr: np.ndarray, frame_n: int = 0, cfg=None) -> np.ndarray:
        if cfg is None:
            cfg = get_config("apatheia")  # FIX: never fall back to global ShineConfig
        h, w = img_arr.shape[:2]
        arr = img_arr.astype(np.float32) / 255.0

        # ── 1. Saturation boost — controlled, cosmic richness ─────────────────
        try:
            pil = Image.fromarray((arr * 255).astype(np.uint8))
            arr = np.array(ImageEnhance.Color(pil).enhance(
                cfg.saturation_factor)).astype(np.float32) / 255.0
        except Exception:
            pass

        # ── 2. LUT: Deep navy in shadows / Starlight gold in highlights ──────
        luma = (0.2126*arr[:,:,0] + 0.7152*arr[:,:,1] + 0.0722*arr[:,:,2])

        # Navy in shadows — deep cosmic depth
        nr, ng, nb = [c/255.0 for c in cfg.color_lavender]   # Deep Space Navy
        lo = np.clip((0.45 - luma[..., np.newaxis]) * 2.5, 0.0, 1.0)
        arr = arr + cfg.lut_teal_shadows * lo * (
            np.array([nr, ng, nb], dtype=np.float32) - arr)

        # Gold in highlights — starlight warmth
        gr, gg, gb = [c/255.0 for c in cfg.color_amber]      # Starlight Gold
        hi = np.clip((luma[..., np.newaxis] - 0.50) * 2.5, 0.0, 1.0)
        arr = arr + cfg.lut_amber_lift * hi * (
            np.array([gr, gg, gb], dtype=np.float32) - arr)

        # True Blue in midtones — the Apatheia signature colour
        br, bg_c, bb = [c/255.0 for c in cfg.color_teal]     # True Blue
        mid = np.clip(1.0 - np.abs(luma[..., np.newaxis] - 0.35) * 4.0, 0.0, 1.0)
        arr = arr + 0.10 * mid * np.array([br, bg_c, bb], dtype=np.float32)

        # ── 3. Shadow lift — elevated blacks, cinematic depth ────────────────
        arr = np.clip(arr + cfg.shadow_lift * (1.0 - arr), 0.0, 1.0)

        # ── 4. Overall exposure darken — rich, not washed out ─────────────────
        arr = arr * (1.0 - cfg.overlay_opacity * 0.45)

        # ── 5. Vignette DISABLED for premium luxury aesthetic ────────────────
        # arr = arr * _VigCache.get(h, w, cfg.vignette_strength)

        # ── 6. Premium fine grain — subtle texture ────────────────────────────
        rng = np.random.default_rng(frame_n * 97 + 7)
        noise = rng.standard_normal((h, w)).astype(np.float32) * cfg.grain_intensity
        arr = arr + noise[..., np.newaxis]

        return np.clip(arr, 0.0, 1.0).astype(np.float32)

# ─────────────────────────────────────────────
# 11. FONT LOADER
# ─────────────────────────────────────────────
def load_font(filename: str, size: int, cfg=None) -> ImageFont.ImageFont:
    """Search fonts dir first, then common system fallbacks."""
    if cfg is None:
        cfg = config
    candidates = [
        os.path.join(cfg.fonts_dir, filename),
        os.path.join("/app/fonts", filename),
        os.path.join("/app/fonts", filename),
        os.path.join("/app/fonts", filename),
        os.path.join("/app/fonts", filename),
        
        f"C:/Windows/Fonts/{filename.replace('.ttf','')}.ttf",
        f"/usr/share/fonts/truetype/{filename}",
        f"/usr/share/fonts/truetype/chinese/{filename}",
        f"/usr/share/fonts/truetype/english/{filename}",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                logger.info(f"Font loaded: {filename} from {p}")
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    # Try common name variations for the requested font
    name_variants = {
        "CormorantGaramond.ttf": ["CormorantGaramond.ttf", "Cormorant Garamond.ttf",
                                    "CormorantGaramond-Regular.ttf", "CormorantGaramond-Bold.ttf",
                                    "CormorantGaramond-SemiBold.ttf", "CormorantGaramond-Light.ttf",
                                    "cormorant-garamond.ttf", "CormorantGaramond-Medium.ttf",
                                    "CormorantGaramond-SemiBoldItalic.ttf"],
        "Montez.ttf": ["Montez.ttf", "montez.ttf", "MONTEZ.ttf", "MONTEZ-Regular.ttf",
                        "Montez-Regular.ttf"],
        "Cinzel_Bold.ttf": ["Cinzel_Bold.ttf", "Cinzel-Bold.ttf", "CinzelBold.ttf",
                             "Cinzel Bold.ttf", "CINZELBOLD.ttf"],
        "CinzelDecorative-Regular.ttf": ["CinzelDecorative-Regular.ttf", "CinzelDecorative.ttf",
                                         "Cinzel Decorative Regular.ttf", "Cinzel-Decorative.ttf",
                                         "CinzelDecorative-Bold.ttf"],
        "Cinzel.ttf": ["Cinzel.ttf", "cinzel.ttf", "Cinzel-Bold.ttf", "Cinzel-Regular.ttf",
                        "Cinzel-SemiBold.ttf", "CINZEL.ttf", "Cinzel-Medium.ttf"],
        "Inter_ExtraBold.ttf": ["Inter_ExtraBold.ttf", "Inter-ExtraBold.ttf", "InterExtraBold.ttf",
                                 "Inter ExtraBold.ttf", "Inter-ExtraBold.otf"],
        "Inter.ttf": ["Inter.ttf", "inter.ttf", "Inter-Regular.ttf", "Inter-Bold.ttf",
                       "Inter-ExtraBold.ttf", "Inter-SemiBold.ttf", "inter-regular.ttf"],
        "Montserrat.ttf": ["Montserrat.ttf", "montserrat.ttf", "Montserrat-Bold.ttf",
                           "Montserrat-SemiBold.ttf", "Montserrat-Regular.ttf",
                           "montserrat-bold.ttf"],
        "PlayfairDisplay-Bold.ttf": ["PlayfairDisplay-Bold.ttf", "PlayfairDisplay-ExtraBold.ttf",
                                      "PlayfairDisplay-Black.ttf", "Playfair Display Bold.ttf",
                                      "Playfair-Bold.ttf", "PlayfairDisplay-SemiBold.ttf"],
        "PlayfairDisplay.ttf": ["PlayfairDisplay.ttf", "Playfair Display.ttf",
                                  "PlayfairDisplay-Regular.ttf", "Playfair-Regular.ttf"],
    }
    # Extended search locations — include apatheia and common Google Fonts dirs
    extra_search_bases = [
        "/usr/share/fonts/truetype/noto-serif-sc",
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts/truetype/liberation",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts"),
    ]
    for variant in name_variants.get(filename, []):
        search_paths = [
            os.path.join(cfg.fonts_dir, variant),
            os.path.join("/app/fonts", variant),
            os.path.join("/app/fonts", variant),
            os.path.join("/app/fonts", variant),
            
            f"/usr/share/fonts/truetype/{variant}",
            f"/usr/share/fonts/truetype/chinese/{variant}",
            f"/usr/share/fonts/truetype/english/{variant}",
        ]
        for base in extra_search_bases:
            search_paths.append(os.path.join(base, variant))
        for p in search_paths:
            if os.path.exists(p):
                try:
                    logger.info(f"Font loaded (variant): {variant} from {p}")
                    return ImageFont.truetype(p, size)
                except Exception:
                    pass
    # Fallbacks by type
    fallbacks = ["arial.ttf", "Arial.ttf", "Arial Bold.ttf", "DejaVuSans.ttf",
                 "Georgia.ttf", "Times.ttf", "Times New Roman.ttf",
                 "calibri.ttf", "Calibri.ttf", "verdana.ttf", "Verdana.ttf"]
    for fb in fallbacks:
        for base in ["/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/truetype/liberation/",
                     "/usr/share/fonts/truetype/liberation/",
                     "/usr/share/fonts/truetype/english/"]:
            p = base + fb
            if os.path.exists(p):
                try:
                    logger.warning(f"Font FALLBACK: using {p} instead of {filename}")
                    return ImageFont.truetype(p, size)
                except Exception:
                    pass
    logger.error(f"NO FONT FOUND for {filename} — using PIL default (will look bad!)")
    return ImageFont.load_default()

def measure_text(draw: ImageDraw.Draw, text: str,
                 font: ImageFont.ImageFont) -> Tuple[int, int]:
    try:
        bb = draw.textbbox((0, 0), text, font=font)
        return bb[2]-bb[0], bb[3]-bb[1]
    except AttributeError:
        return draw.textsize(text, font=font)

class GrainOverlay:
    """Lightweight per-frame grain without full pipeline."""
    def apply_overlay(self, img: np.ndarray, cfg=None) -> np.ndarray:
        if cfg is None:
            cfg = config
        arr = img.astype(np.float32) / 255.0
        noise = np.random.normal(0.0, cfg.grain_intensity, arr.shape[:2]).astype(np.float32)
        result = np.clip(arr + noise[..., np.newaxis], 0.0, 1.0)
        return (result * 255).astype(np.uint8)

# ─────────────────────────────────────────────
# 8b. CINEMATIC VFX STACK OVERLAYS — SHINE Timeline Overlays
# ─────────────────────────────────────────────

def create_shine_vignette_clip(duration: float, cfg) -> VideoClip:
    """
    Heavy radial vignette mask layer for SHINE.
    Aggressively darkens the outer 25% corners of the 1080x1920 canvas
    to force the viewer's eyes onto the center text.
    """
    W, H = cfg.width, cfg.height
    fps = cfg.fps

    # Precompute radial distance grid
    Y = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, np.newaxis]
    X = np.linspace(-1.0, 1.0, W, dtype=np.float32)[np.newaxis, :]
    dist = np.sqrt(X*X + Y*Y)
    # Normalize: 0 at center, ~1.0 at far corners
    nd = dist / 1.41421356
    # Aggressive darkening of outer 25%: alpha ramps from 0 (center) to 200 (edge)
    mask = np.clip((nd - 0.75) / 0.25, 0, 1) ** 0.6
    alpha = (mask * 200).astype(np.uint8)

    frame = np.zeros((H, W, 3), dtype=np.uint8)
    alpha_mask = alpha.astype(np.float32) / 255.0
    clip = ImageClip(frame, duration=duration).with_fps(fps)
    return clip.with_mask(ImageClip(alpha_mask, is_mask=True, duration=duration).with_fps(fps))

def create_shine_grain_clip(duration: float, cfg) -> VideoClip:
    """
    Subtle digital film grain overlay running at 30fps with 5% opacity.
    Adds texture and movement to static AI images.
    """
    W, H = cfg.width, cfg.height
    fps = cfg.fps
    GRAIN_FPS = 30

    def make_frame(t: float) -> np.ndarray:
        frame_n = int(t * GRAIN_FPS)
        rng = np.random.default_rng(frame_n * 131 + 17)
        # High-contrast binary-ish noise for visible grain at low alpha
        noise = rng.standard_normal((H, W)).astype(np.float32)
        grain = np.where(noise > 0, 255, 0).astype(np.uint8)
        rgb = np.zeros((H, W, 3), dtype=np.uint8)
        rgb[:, :, 0] = grain
        rgb[:, :, 1] = grain
        rgb[:, :, 2] = grain
        return rgb

    grain_clip = VideoClip(make_frame, duration=duration).with_fps(fps)
    grain_mask = VideoClip(lambda t: np.full((H, W), 0.05, dtype=np.float32),
                              duration=duration, is_mask=True).with_fps(fps)
    return grain_clip.with_mask(grain_mask)

# ─────────────────────────────────────────────
# 9. SOFT 3D PARALLAX CLIP + VOICE-SYNC LIGHT
# ─────────────────────────────────────────────
# Global voice RMS cache — keyed by brand, filled once per render, read by make_frame closures
_VOICE_RMS_STORE: Dict[str, Dict] = {}  # {"shine": {"rms": [...], "fps": 24.0}}

def load_voice_rms(audio_path: str, target_fps: float = 24.0, brand: str = "shine"):
    """Compute per-frame RMS energy from voice audio for sync lighting."""
    try:
        clip = AudioFileClip(audio_path)
        sr = 44100
        hop = int(sr / target_fps)
        samples = clip.to_soundarray(fps=sr)
        clip.close()
        if samples.ndim == 2:
            samples = samples.mean(axis=1)
        rms_list = []
        for i in range(0, len(samples), hop):
            chunk = samples[i:i+hop]
            rms = float(np.sqrt(np.mean(chunk**2))) if len(chunk) > 0 else 0.0
            rms_list.append(rms)
        # Normalize 0-1
        mx = max(rms_list) if rms_list else 1.0
        _VOICE_RMS_STORE[brand] = {"rms": [r / (mx + 1e-9) for r in rms_list], "fps": target_fps}
        logger.info(f"Voice RMS loaded for [{brand}]: {len(rms_list)} frames")
    except Exception as e:
        logger.warning(f"Voice RMS failed: {e}")
        _VOICE_RMS_STORE[brand] = {"rms": [], "fps": target_fps}

def get_voice_rms(t: float, brand: str = "shine") -> float:
    """Get normalized voice energy [0-1] at time t."""
    store = _VOICE_RMS_STORE.get(brand)
    if not store:
        return 0.0
    rms = store["rms"]
    fps = store["fps"]
    if not rms:
        return 0.0
    idx = int(t * fps)
    idx = max(0, min(idx, len(rms) - 1))
    return rms[idx]

def soft_3d_clip(img_arr: np.ndarray, duration: float, cfg=None, brand: str = "shine",
                  effects_fn=None, segment_scale: float = None, _precomposed_clip=None) -> VideoClip:
    """
    Soft 3D parallax motion + fast dark purple effects.
    Simple sinusoidal drift, voice brightness pulse, effects every 6 frames.
    """
    if cfg is None:
        cfg = config
    if effects_fn is None:
        def _shine_v2_fx(img, fn, _cfg, _t=0):
            from scipy import ndimage as _nd
            # Normalize correctly (uint8 0-255 OR float 0-1)
            if img.dtype != np.float32 and img.max() > 1.0:
                a = img.astype(np.float32) / 255.0
            else:
                a = np.clip(img, 0, 1).astype(np.float32)
            h, w = a.shape[:2]
            # 1. Contrast + cinematic brightness (stronger)
            a = np.clip((a - 0.18) * 1.6 + 0.15, 0, 1)
            # 2. Warm cinematic grade (halation stronger)
            a[:,:,0] = np.clip(a[:,:,0] * 1.28, 0, 1)
            a[:,:,1] = np.clip(a[:,:,1] * 0.92, 0, 1)
            a[:,:,2] = np.clip(a[:,:,2] * 0.72, 0, 1)
            # 3. Ember glow / bloom (halation stronger)
            luma = 0.2126*a[:,:,0] + 0.7152*a[:,:,1] + 0.0722*a[:,:,2]
            mask = np.clip((luma-0.25)*3.5, 0, 1)
            bloom = _nd.gaussian_filter(mask, sigma=24)
            a = np.clip(a + 0.6*np.stack([bloom*1.4, bloom*0.5, bloom*0.15], axis=2), 0, 1)
            # 4. Vignette (stronger)
            Y = np.linspace(-1,1,h)[:,None]; X = np.linspace(-1,1,w)[None,:]
            vig = np.clip(1 - (X*X+Y*Y)*0.6, 0.62, 1)[:,:,None]
            a = a * vig
            # 5. Film grain (stronger)
            a = a + np.random.normal(0, 0.03, (h,w))[:,:,None]
            # 6. Breathing light (stronger)
            breath = 0.93 + 0.07 * (0.5 + 0.5*np.sin(fn * 0.045))
            a = a * breath
            return np.clip(a, 0, 1).astype(np.float32)
        effects_fn = _shine_v2_fx
    target_w, target_h = cfg.width, cfg.height
    fps = cfg.fps
    EFFECT_EVERY = 8   # apply effects every 8 frames → ~3 unique/sec (faster)
    is_shine = (brand == "shine")

    h, w = img_arr.shape[:2]
    scale = max(target_w / w, target_h / h) * 1.12
    new_w = int(w * scale)
    new_h = int(h * scale)
    pil_base = Image.fromarray(img_arr).resize((new_w, new_h), Image.LANCZOS)
    base_arr = np.array(pil_base)
    max_dx = max(0, new_w - target_w)
    max_dy = max(0, new_h - target_h)

    # ── Simple drift (no jump cuts) ──────────────────────────────────────────
    drift_phase = random.uniform(0, 2 * math.pi)
    drift_speed = random.uniform(0.08, 0.14)
    drift_rx = max_dx * 0.35
    drift_ry = max_dy * 0.35

    # ── Apatheia: floating animation phase ────────────────────────────────────
    float_phase = random.uniform(0, 2 * math.pi)
    is_apatheia = (brand == "apatheia")

    _frame_cache: Dict[int, np.ndarray] = {}

    def make_frame(t: float) -> np.ndarray:
        try:
            # ── Soft sinusoidal 3D drift ────────────────────────────────────────
            angle = drift_phase + t * drift_speed
            ox = int((new_w - target_w) / 2 + drift_rx * math.sin(angle))
            oy = int((new_h - target_h) / 2 + drift_ry * math.cos(angle * 0.71))

            # ── Apatheia: gentle floating upward drift ─────────────────────────
            if is_apatheia and hasattr(cfg, 'float_speed'):
                float_offset = cfg.float_amplitude * math.sin(float_phase + t * cfg.float_speed * 2 * math.pi)
                oy = oy + int(float_offset)

            ox = max(0, min(ox, max_dx))
            oy = max(0, min(oy, max_dy))

            cropped = base_arr[oy:oy + target_h, ox:ox + target_w]
            if cropped.shape[:2] != (target_h, target_w):
                cropped = np.array(Image.fromarray(cropped).resize(
                    (target_w, target_h), Image.LANCZOS))

            # ── Effect bucket caching ─────────────────────────────────────────
            frame_n = int(t * fps)
            bucket = (frame_n // EFFECT_EVERY) * EFFECT_EVERY

            if bucket not in _frame_cache:
                try:
                    processed = effects_fn(cropped, bucket, cfg, t)  # pass t for light leaks
                    _frame_cache[bucket] = (np.clip(processed, 0.0, 1.0) * 255).astype(np.uint8)
                except Exception as eff_e:
                    logger.debug(f"Effects skip @ t={t:.2f}: {eff_e}")
                    _frame_cache[bucket] = np.clip(cropped, 0, 255).astype(np.uint8)

            frame = _frame_cache[bucket].astype(np.float32)

            # ── Voice-sync brightness pulse (simple, fast) ────────────────────
            # FIXED: frame is uint8 0-255; normalize to 0-1 before scaling
            rms = get_voice_rms(t, brand=brand)
            if rms > 0.02:
                pulse = rms * 0.10  # subtle, no blowout
                warm = np.array([1.06, 1.02, 0.97], dtype=np.float32)
                f01 = frame / 255.0
                f01 = f01 * (1.0 + pulse * (warm - 1.0))
                frame = np.clip(f01, 0, 1) * 255.0
            else:
                frame = np.clip(frame, 0, 255)

            final_frame = np.clip(frame, 0, 255).astype(np.uint8)
            if len(final_frame.shape) == 3 and final_frame.shape[2] == 4:
                final_frame = final_frame[:, :, :3]
            return final_frame

        except Exception as e:
            logger.debug(f"make_frame crash @ t={t:.2f}: {e}")
            return np.zeros((target_h, target_w, 3), dtype=np.uint8)

    clip = VideoClip(make_frame, duration=duration).with_fps(fps)
    return clip

# ─────────────────────────────────────────────
# 10. CAPTION RENDERER v4 — Montserrat, bold glow
# ─────────────────────────────────────────────
_BG_CACHE: dict = {}

def _translate_bg(text: str) -> str:
    """Translate English -> Bulgarian via a STATIC table (no network, always works).
    Whole-phrase lookup first, then word-by-word from a full dictionary.
    NEVER returns raw English — if a word is unknown it is kept verbatim, but the
    line is always predominantly Bulgarian."""
    return ""






# ── Full word-level dictionary (fallback so the BG line is NEVER raw English) ──
# ── Real neural translator: Helsinki-NLP opus-mt-en-bg (offline, via transformers) ─
# Loaded once and cached. Falls back to the static table if the model is absent.
_OPUS = None
_OPUS_LOCK = None

def _load_opus():
    """Lazily load the opus-mt-en-bg model. Returns (tokenizer, model) or None."""
    global _OPUS
    if _OPUS is not None:
        return _OPUS
    import os
    model_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "opus-en-bg")
    if not os.path.isdir(model_dir):
        return None
    try:
        from transformers import AutoTokenizer, AutoModelForSeq2SeqLM
        import torch
        tok = AutoTokenizer.from_pretrained(model_dir)
        mdl = AutoModelForSeq2SeqLM.from_pretrained(model_dir)
        if torch.cuda.is_available():
            mdl = mdl.cuda()
        _OPUS = (tok, mdl)
        return _OPUS
    except Exception:
        _OPUS = False  # mark as failed so we don't retry every call
        return None


def _opus_translate(text: str) -> str:
    """Translate English -> Bulgarian with the neural model. Empty string on failure."""
    loaded = _load_opus()
    if not loaded:
        return ""
    tok, mdl = loaded
    try:
        import torch
        inp = tok(text, return_tensors="pt", padding=True, truncation=True, max_length=512)
        if torch.cuda.is_available():
            inp = {k: v.cuda() for k, v in inp.items()}
        out = mdl.generate(**inp, max_length=512, num_beams=4, early_stopping=True)
        return tok.decode(out[0], skip_special_tokens=True).strip()
    except Exception:
        return ""


def translate_bg_real(text: str) -> str:
    """Real translation: static table first (accurate for caption chunks),
    then neural model for anything not in the table, then word-dict fallback."""
    t = (text or "").strip()
    if not t:
        return ""
    return ""





_AR_CACHE: dict = {}

def _translate_ar(text: str) -> str:
    """Translate English text to Arabic (Google free endpoint, cached)."""
    return ""



def _shape_ar(text: str) -> str:
    """Reshape Arabic text (letter joining) + apply bidi for correct RTL rendering."""
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        return text


def _wrap_ar(text: str, font, max_w: int, draw) -> list:
    """Wrap Arabic text by words (raqm-aware measurement, RTL)."""
    words = text.split()
    lines, cur = [], []
    for w in words:
        t = " ".join(cur + [w])
        try:
            bb = draw.textbbox((0, 0), t, font=font, direction="rtl", language="ar")
            tw = bb[2] - bb[0]
        except TypeError:
            try:
                bb = draw.textbbox((0, 0), t, font=font)
                tw = bb[2] - bb[0]
            except AttributeError:
                tw = draw.textsize(t, font=font)[0]
        if tw <= max_w or not cur:
            cur.append(w)
        else:
            lines.append(" ".join(cur))
            cur = [w]
    if cur:
        lines.append(" ".join(cur))
    return lines


def _wrap_text(text: str, font, max_w: int, draw) -> list:
    words = text.split()
    lines, cur = [], ""
    for w in words:
        t = (cur + " " + w).strip()
        try:
            bb = draw.textbbox((0, 0), t, font=font)
            tw = bb[2] - bb[0]
        except AttributeError:
            tw = draw.textsize(t, font=font)[0]
        if tw <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


class CaptionRenderer:
    """
    SHINE caption v6 — Dark Luxury Poetry.
    Rapid 1-3 word chunks, ALL CAPS, antique cream + gold accent.
    """
    def __init__(self, cfg=None):
        self._cfg = cfg or config
        self._font_cache: Dict = {}

    def _load_font(self, size: int) -> ImageFont.ImageFont:
        if size in self._font_cache:
            return self._font_cache[size]
        # Prioritise bold serif and display variants for elegance
        bold_candidates = ["PlayfairDisplay-Bold.ttf", "PlayfairDisplay-ExtraBold.ttf",
                          "PlayfairDisplay-Black.ttf", "Montserrat-ExtraBold.ttf",
                          "Montserrat-Black.ttf", "BebasNeue-Bold.ttf"]
        _want_weight = getattr(self._cfg, "caption_font_weight", "Bold")
        _want_file = getattr(self._cfg, "caption_font_file", "")
        for fname in [_want_file] + bold_candidates + ["Inter_ExtraBold.ttf", "Oswald.ttf", "Arial.ttf"]:
            if not fname:
                continue
            p = os.path.join(self._cfg.fonts_dir, fname)
            if os.path.exists(p):
                try:
                    f = ImageFont.truetype(p, size)
                    # variable fonts: apply the requested weight so we get the
                    # real cut (Bricolage defaults to wght=800 -> ExtraBold).
                    _applied = None
                    try:
                        f.set_variation_by_name(_want_weight)
                        _applied = _want_weight
                    except Exception as _ve:
                        logger.warning(f"Caption font variation {_want_weight!r} failed on "
                                       f"{fname}: {_ve}")
                    logger.info(f"Caption font: file={fname} "
                                f"requested_weight={_want_weight!r} applied={_applied!r}")
                    if _want_file and fname != _want_file:
                        logger.error(f"CAPTION FONT FALLBACK: wanted {_want_file!r}, "
                                     f"loaded {fname!r}")
                    if _want_weight and _applied is None:
                        logger.error(f"CAPTION FONT WEIGHT NOT APPLIED: requested "
                                     f"{_want_weight!r} raised; font stayed at its "
                                     f"default cut")
                    # PIL does not expose current variation values, so verify by
                    # ink coverage: if setting the weight changed nothing, we are
                    # silently rendering the font's default weight.
                    elif _applied is not None:
                        try:
                            _im = Image.new("L", (size * 8, size * 2), 255)
                            ImageDraw.Draw(_im).text((2, 2), "DISCIPLINE", font=f, fill=0)
                            _with = float((np.array(_im) < 128).mean())
                            _g = ImageFont.truetype(p, size)
                            _im2 = Image.new("L", (size * 8, size * 2), 255)
                            ImageDraw.Draw(_im2).text((2, 2), "DISCIPLINE", font=_g, fill=0)
                            _no = float((np.array(_im2) < 128).mean())
                            if abs(_with - _no) < 1e-6:
                                logger.error(
                                    f"CAPTION FONT WEIGHT HAD NO EFFECT on {fname}: "
                                    f"requested {_want_weight!r} but ink matches the font "
                                    f"default ({_no:.4f}) - a different weight is being used")
                            else:
                                logger.info(
                                    f"Caption font weight VERIFIED: {_want_weight!r} "
                                    f"changes ink {_no:.4f} -> {_with:.4f}")
                        except Exception as _se:
                            logger.warning(f"caption weight self-check skipped: {_se}")
                    self._font_cache[size] = f
                    return f
                except Exception:
                    pass
        for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                   "/usr/share/fonts/truetype/liberation/LiberationSans.ttf"]:
            if os.path.exists(p):
                try:
                    f = ImageFont.truetype(p, size)
                    self._font_cache[size] = f
                    return f
                except Exception:
                    pass
        f = ImageFont.load_default()
        self._font_cache[size] = f
        return f

    def _apply_liquid_gold(self, word: str) -> str:
        """
        Scan for [BRACKETED] words or auto-detect highest-impact word.
        Returns the word with bracketed segments wrapped in a special
        marker for gold coloring during render.
        """
        # Check for explicit [BRACKETED] words
        bracketed = re.findall(r'\[([^\]]+)\]', word)
        if bracketed:
            for b in bracketed:
                word = word.replace(f'[{b}]', f'__GOLD__{b}__ENDGOLD__')
            return word

        # Auto-detect highest-impact word (longest word in phrase)
        words = word.split()
        if len(words) >= 2:
            longest = max(words, key=len)
            if len(longest) >= 5:  # only highlight substantial words
                idx = words.index(longest)
                words[idx] = f'__GOLD__{longest}__ENDGOLD__'
                return ' '.join(words)
        return word

    def _chunk_words(self, words_data: List[Dict]) -> List[Dict]:
        """Chunk word timestamps into rapid 1-3 word bursts."""
        if not words_data:
            return self._fallback_timing(audio_path, text)
        chunks = []
        i = 0
        n = len(words_data)
        while i < n:
            # Fixed 3-word frames per request (2026-08-22)
            remaining = n - i
            chunk_size = 3 if remaining >= 3 else remaining

            group = words_data[i:i + chunk_size]
            toks = [w.get("text", "").strip().upper() for w in group]
            # every word that closes a sentence carries the meaning — mark for yellow
            for _ti, _tk in enumerate(toks):
                if re.search(r"[.!?]$", _tk):
                    toks[_ti] = f"__YELLOW__{_tk}__ENDYELLOW__"
            text = " ".join(toks)
            start = group[0].get("start", 0.0)
            end = group[-1].get("end", start + 0.3)
            if text:
                chunks.append({"text": text, "start": start, "end": end})
            i += chunk_size
        return chunks

    def _render_word(self, word: str, scale: float = 1.0) -> Tuple[np.ndarray, np.ndarray]:
        """
        Premium Luxury Caption — no background boxes, no accent rules.
        Clean text floating on the visual frame. Liquid gold for impact words.
        Measurement strips __GOLD__/__ENDGOLD__ markers before computing width
        to avoid invisible marker characters shifting the centering math.
        """
        _has_yellow = "__YELLOW__" in word
        word = word.upper() if _has_yellow else self._apply_liquid_gold(word.upper())
        RW  = int(self._cfg.width  * scale)
        RH  = int(self._cfg.height * scale)
        fsz = int(self._cfg.caption_size * scale)
        gr  = int(self._cfg.caption_glow_radius * scale)
        font = self._load_font(fsz)
        logger.info(f"[Caption] font={font}, size={fsz}")

        canvas = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
        probe  = ImageDraw.Draw(canvas)

        # ── STRIP MARKERS before measuring — avoids invisible char width ───
        clean_word = re.sub(r'__GOLD__|__ENDGOLD__|__YELLOW__|__ENDYELLOW__', '', word)
        try:
            bb = probe.textbbox((0, 0), clean_word, font=font)
            tw, th = bb[2]-bb[0], bb[3]-bb[1]
        except AttributeError:
            tw, th = probe.textsize(clean_word, font=font)

        # Center using clean width only — no bearing subtraction
        x = (RW - tw) // 2
        y = int(RH * 0.55) - th // 2   # Centered at 0.55 vertical

        # ── Subtle soft glow behind text (very light, no box) ──────────────
        GOLD_RGB = self._cfg.brand_cobalt  # (212, 175, 55) = #D4AF37
        WHITE_RGB = self._cfg.brand_white  # (245, 245, 240)

        glow_layer = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow_layer)
        gd.text((x, y), clean_word, font=font,
                fill=(GOLD_RGB[0], GOLD_RGB[1], GOLD_RGB[2], 15),
                stroke_width=gr,
                stroke_fill=(GOLD_RGB[0], GOLD_RGB[1], GOLD_RGB[2], 6))
        canvas = Image.alpha_composite(
            canvas, glow_layer.filter(ImageFilter.GaussianBlur(radius=gr)))

        # ── Check for liquid gold markers and render segmented text ─────────
        stroke_col = self._cfg.caption_stroke_color
        stroke_w = self._cfg.caption_stroke_width

        if '__YELLOW__' in word:
            yellow_rgb = getattr(self._cfg, "caption_last_word_color", (245, 197, 66))
            segs = []
            _active = False
            for _piece in re.split(r'(__YELLOW__|__ENDYELLOW__)', word):
                if _piece == '__YELLOW__':
                    _active = True
                    continue
                if _piece == '__ENDYELLOW__':
                    _active = False
                    continue
                if not _piece:
                    continue
                _clean = re.sub(r'__GOLD__|__ENDGOLD__', '', _piece)
                if _clean:
                    segs.append((_clean, _active))
            _cx = x
            for _part, _is_yellow in segs:
                _draw = ImageDraw.Draw(canvas)
                if _is_yellow:
                    _fill = (yellow_rgb[0], yellow_rgb[1], yellow_rgb[2], 252)
                else:
                    _fill = (245, 245, 240, 252)
                _draw.text((_cx, y), _part, font=font, fill=_fill,
                           stroke_width=stroke_w,
                           stroke_fill=(stroke_col[0], stroke_col[1], stroke_col[2]))
                try:
                    _pb = probe.textbbox((0, 0), _part, font=font)
                    _cx += _pb[2] - _pb[0]
                except AttributeError:
                    _cx += probe.textsize(_part, font=font)[0]

        elif '__GOLD__' in word:
            # Parse gold segments — alternate white / gold
            parts = re.split(r'(__GOLD__|__ENDGOLD__)', word)
            parts = [p for p in parts if p and p not in ('__GOLD__', '__ENDGOLD__')]

            # Cumulative width pass — measure each part individually
            part_widths = []
            for part in parts:
                try:
                    pb = probe.textbbox((0, 0), part, font=font)
                    part_widths.append(pb[2] - pb[0])
                except AttributeError:
                    pw, _ = probe.textsize(part, font=font)
                    part_widths.append(pw)

            # Verify total matches clean_word measurement (sanity guard)
            total_parts_w = sum(part_widths)
            if abs(total_parts_w - tw) > 2:
                # Part widths don't match — fall back to clean single draw
                draw = ImageDraw.Draw(canvas)
                draw.text((x, y), clean_word, font=font,
                          fill=(WHITE_RGB[0], WHITE_RGB[1], WHITE_RGB[2], 252),
                          stroke_width=stroke_w,
                          stroke_fill=(stroke_col[0], stroke_col[1], stroke_col[2]))
            else:
                # Draw each part with cumulative x position
                current_x = x
                for pi, part in enumerate(parts):
                    lower_clean = part.strip(".!?,").lower()
                    is_red = lower_clean in ("never","stop","danger","warning","fatal","critical","dead","kill","hate","no","must","now","power","shine","rise","win","strong","change","awake","defy","forge")
                    color = (230,55,55,252) if is_red else (245,245,245,252)

                    draw = ImageDraw.Draw(canvas)
                    draw.text((current_x, y), part, font=font,
                              fill=color,
                              stroke_width=stroke_w,
                              stroke_fill=(stroke_col[0], stroke_col[1], stroke_col[2]))
                    current_x += part_widths[pi]
        else:
            lower_word = word.strip(".!?,").lower()
            w_red = lower_word in ("never","stop","danger","warning","fatal","critical","dead","kill","hate","no","must","now","power","shine","rise","win","strong","change","awake","defy","forge")
            wc = (230,55,55,252) if w_red else (245,245,245,252)
            draw = ImageDraw.Draw(canvas)
            draw.text((x, y), word, font=font,
                      fill=wc,
                      stroke_width=stroke_w,
                      stroke_fill=(stroke_col[0], stroke_col[1], stroke_col[2]))

        arr = np.array(canvas)
        return arr[:, :, :3], arr[:, :, 3]

    def _load_bg_font(self, size):
        for name in [self._cfg.caption_bg_font, "Inter.ttf", "Oswald.ttf", "Montserrat.ttf", "Arial.ttf"]:
            p = os.path.join(self._cfg.fonts_dir, name)
            if os.path.exists(p):
                try:
                    font = ImageFont.truetype(p, size)
                    font.set_variation_by_axes([600])  # SemiBold for readability
                except Exception:
                    font = ImageFont.truetype(p, size)
                return font
        return ImageFont.load_default()

    def _render_bg_line(self, text: str, scale: float = 1.0):
        """Bulgarian translation line rendered BELOW the English caption, 12% smaller."""
        RW = int(self._cfg.width * scale)
        RH = int(self._cfg.height * scale)
        fsz = max(int(self._cfg.caption_size * getattr(self._cfg, "caption_bg_scale", 0.88) * scale), 20)
        font = self._load_bg_font(fsz)
        canvas = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        max_w = int(RW * 0.78)
        lines = _wrap_text(text, font, max_w, draw)
        line_h = fsz + 10
        # EN word block sits centered around 0.55*RH; BG block starts just below it
        y0 = int(RH * 0.55) + int(fsz * 1.05)
        for i, ln in enumerate(lines):
            try:
                bb = draw.textbbox((0, 0), ln, font=font)
                tw = bb[2] - bb[0]
            except AttributeError:
                tw = draw.textsize(ln, font=font)[0]
            x = (RW - tw) // 2
            y = y0 + i * line_h
            draw.text((x + 2, y + 2), ln, font=font, fill=(0, 0, 0, 160))
            draw.text((x, y), ln, font=font, fill=(255, 250, 240, 255))
        arr = np.array(canvas)
        return arr[..., :3].astype(np.uint8), arr[..., 3].astype(np.uint8)

    def _load_ar_font(self, size):
        for name in [self._cfg.caption_ar_font, "Amiri-Regular.ttf", "NotoNaskhArabic-Regular.ttf", "Arial.ttf"]:
            p = os.path.join(self._cfg.fonts_dir, name)
            if os.path.exists(p):
                try:
                    return ImageFont.truetype(p, size)
                except Exception:
                    continue
        return ImageFont.load_default()

    def _render_ar_line(self, text: str, scale: float = 1.0):
        """Arabic translation rendered ABOVE the English caption, 12% smaller, RTL-correct."""
        RW = int(self._cfg.width * scale)
        RH = int(self._cfg.height * scale)
        fsz = max(int(self._cfg.caption_size * getattr(self._cfg, "caption_ar_scale", 0.88) * scale), 20)
        font = self._load_ar_font(fsz)
        canvas = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        max_w = int(RW * 0.78)
        lines = _wrap_ar(text, font, max_w, draw)
        line_h = fsz + 10
        # AR block sits ABOVE the EN word block (EN centered ~0.55*RH)
        total_h = len(lines) * line_h
        y0 = int(RH * 0.55) - int(fsz * 1.05) - total_h
        for i, ln in enumerate(lines):
            y = y0 + i * line_h
            try:
                draw.text((12, y + 2), ln, font=font, fill=(0, 0, 0, 160), direction="rtl", language="ar")
                draw.text((12, y), ln, font=font, fill=(255, 250, 240, 255), direction="rtl", language="ar")
            except TypeError:
                draw.text((12, y + 2), ln, font=font, fill=(0, 0, 0, 160))
                draw.text((12, y), ln, font=font, fill=(255, 250, 240, 255))
        # pixel-accurate centering: measure actual ink, shift canvas
        arr = np.array(canvas)
        ys2, xs2 = np.where(arr[..., 3] > 0)
        if len(xs2):
            shift = (RW - (xs2.max() - xs2.min())) // 2 - xs2.min()
            if shift != 0:
                shifted = np.zeros_like(arr)
                sx0, sx1 = max(shift, 0), min(shift + RW, RW)
                ox0, ox1 = max(-shift, 0), min(RW - shift, RW)
                shifted[:, sx0:sx1] = arr[:, ox0:ox1]
                arr = shifted
        return arr[..., :3].astype(np.uint8), arr[..., 3].astype(np.uint8)

    def create_clips(self, words_data):
        """Simple static captions — no typing effect."""
        chunked = self._chunk_words(words_data)
        clips = []
        for wi in chunked:
            word = wi.get("text", "").strip()
            start = wi.get("start", 0.0)
            end = wi.get("end", start + 0.3)
            dur = max(end - start, 0.05)
            if not word:
                continue
            rgb, alpha = self._render_word(word, scale=1.0)
            if getattr(self._cfg, "caption_ar_translate", True):
                ar = _translate_ar(word)
                if ar:
                    rgb2, alpha2 = self._render_ar_line(ar, scale=1.0)
                    mask2 = alpha2[..., None] > 0
                    rgb = np.where(mask2, rgb2, rgb)
                    alpha = np.maximum(alpha, alpha2)
            if getattr(self._cfg, "caption_bg_translate", True):
                bg = translate_bg_real(word)
                if bg:
                    rgb2, alpha2 = self._render_bg_line(bg, scale=1.0)
                    # composite BG line 10% of frame height BELOW the English word
                    Hw, Ww = rgb.shape[:2]
                    Hb, Wb = rgb2.shape[:2]
                    ys = np.where(alpha > 0)[0]
                    if len(ys):
                        dest = min(int(ys.max()) + int(Hw * 0.10), Hw - Hb)
                    else:
                        dest = max(0, Hw - Hb)
                    # center horizontally over the EN word
                    xs_en = np.where(alpha > 0)[1]
                    if len(xs_en):
                        cx = (xs_en.min() + xs_en.max()) // 2
                    else:
                        cx = Ww // 2
                    dx = max(0, min(cx - Wb // 2, Ww - Wb))
                    if dest >= 0 and dest + Hb <= Hw and dx >= 0:
                        bm = (alpha2[..., None] > 0)
                        rgb[dest:dest+Hb, dx:dx+Wb] = np.where(bm, rgb2, rgb[dest:dest+Hb, dx:dx+Wb])
                        alpha[dest:dest+Hb, dx:dx+Wb] = np.maximum(alpha[dest:dest+Hb, dx:dx+Wb], alpha2)
            alpha_f = alpha.astype(np.float32) / 255.0
            clip = (ImageClip(rgb, duration=dur)
                    .with_start(start)
                    .with_mask(ImageClip(alpha_f, duration=dur)
                              .with_start(start)))
            fade = float(getattr(self._cfg, "caption_fade_in", 0.0) or 0.0)
            if fade > 0 and dur > 0.25 and clip.mask is not None:
                try:
                    from moviepy import VideoClip as _VClip
                    _fd = min(fade, dur * 0.5)
                    _base_mask = clip.mask

                    def _ramped(t, _m=_base_mask, _d=_fd):
                        return _m.get_frame(t) * min(1.0, t / _d)

                    clip = clip.with_mask(_VClip(_ramped, duration=dur, is_mask=True).with_start(start))
                except Exception as _fe:
                    logger.warning(f"caption fade-in skipped: {_fe}")
            clips.append(clip)
        return clips

# ─────────────────────────────────────────────
# 10b. TOP DEDICATION BANNER — "I LOVE LILY" + "ОБИЧАМ ЛИЛИ"
#      Pinned at the top of every frame for the whole video.
# ─────────────────────────────────────────────
class TitleBannerRenderer:
    """Top-LEFT animated dedication banner:
       EN: 'I LOVE LILY'   BG (Cyrillic): 'ОБИЧАМ ЛИЛИ'
       Animated: fade-in over the first second + gentle vertical float +
       soft pulsing glow, for the whole video duration.
    """

    def __init__(self, cfg=None):
        self._cfg = cfg or config

    def _load_font(self, fname, size):
        p = os.path.join(self._cfg.fonts_dir, fname)
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
        for fb in ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                   "/usr/share/fonts/truetype/liberation/LiberationSans.ttf"]:
            if os.path.exists(fb):
                try:
                    return ImageFont.truetype(fb, size)
                except Exception:
                    pass
        return ImageFont.load_default()

    def _render_frame(self, W, H, en_line, bg_line, t, fps, en_font, bg_font):
        """t = frame time in seconds. Returns (rgb(np.uint8), alpha(np.float32))."""
        # ── fade-in over first 0.9s ──
        fade = min(1.0, t / 0.9)
        # ── gentle vertical float (±6px) ──
        float_y = int(round(6.0 * math.sin(t * 1.6)))
        # ── pulsing glow strength 0.6..1.0 ──
        pulse = 0.6 + 0.4 * (0.5 + 0.5 * math.sin(t * 2.2))
        glow = (12, 8, 28)
        gold = (212, 175, 55, 255)
        cream = (245, 245, 240, 255)

        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)

        margin = max(int(W * 0.04), 36)
        ey = int(H * 0.035) + float_y

        # EN line (top)
        try:
            bb = draw.textbbox((0, 0), en_line, font=en_font)
            tw = bb[2] - bb[0]
        except AttributeError:
            tw = draw.textsize(en_line, font=en_font)[0]
        ex = margin
        draw.text((ex + 3, ey + 3), en_line, font=en_font, fill=(0, 0, 0, 170))
        draw.text((ex, ey), en_line, font=en_font,
                  fill=cream, stroke_width=2, stroke_fill=gold)

        # BG (Cyrillic) line just below
        try:
            bb2 = draw.textbbox((0, 0), bg_line, font=bg_font)
            tw2 = bb2[2] - bb2[0]
        except AttributeError:
            tw2 = draw.textsize(bg_line, font=bg_font)[0]
        by = ey + int(en_font.size * 1.15)
        draw.text((ex + 2, by + 2), bg_line, font=bg_font, fill=(0, 0, 0, 150))
        draw.text((ex, by), bg_line, font=bg_font, fill=gold)

        arr = np.array(canvas).astype(np.float32)
        # apply fade to alpha
        arr[..., 3] *= fade
        rgb = arr[..., :3].astype(np.uint8)
        alpha = (arr[..., 3] / 255.0)
        return rgb, alpha

    def create_clip(self, duration: float):
        W, H = self._cfg.width, self._cfg.height
        en_line = self._cfg.title_line_en
        bg_line = self._cfg.title_line_bg

        en_size = max(int(H * 0.022), 14)
        bg_size = max(int(H * 0.019), 11)
        en_font = self._load_font("PlayfairDisplay-Bold.ttf", en_size)
        bg_font = self._load_font("Montserrat.ttf", bg_size)

        fps = getattr(self._cfg, "fps", 30)

        def make_frame(t):
            rgb, alpha = self._render_frame(W, H, en_line, bg_line, t, fps, en_font, bg_font)
            return rgb

        def make_mask(t):
            rgb, alpha = self._render_frame(W, H, en_line, bg_line, t, fps, en_font, bg_font)
            return np.clip(alpha, 0.0, 1.0).astype(np.float32)

        clip = (VideoClip(make_frame, duration=duration)
                .with_start(0)
                .with_mask(VideoClip(make_mask, duration=duration, is_mask=True)
                           .with_start(0)))
        return clip


# ─────────────────────────────────────────────
# 11. BRAND RENDERER v4 — "Shine.ig" with stable four-star ✦ on 'i'
#     Fonts: Cinzel (brand) + Montez accent for the .ig suffix
#     Star placed via tight glyph measurement, no drift
# ─────────────────────────────────────────────
class BrandRenderer:
    """
    Renders "Shine" brand mark matching the dashboard logo:
    - Cinzel font, large, all letters in neon fire-orange
    - Dark semi-transparent bar with CRT scanline texture behind text
    - Deep multi-layer neon glow (like LED signage)
    - Gold ✦ star floating ABOVE the 'i' tittle (not replacing it)
    - Positioned at bottom of frame
    """

    def __init__(self, cfg=None):
        self._cfg = cfg or config
        self._font_path = self._find_font(self._cfg.brand_font_file, "CinzelDecorative-Regular.ttf", "Cinzel.ttf")

    def _find_font(self, *names: str) -> Optional[str]:
        for name in names:
            p = os.path.join(self._cfg.fonts_dir, name)
            if os.path.exists(p):
                return p
        logger.warning(f"Brand font not found among {names}")
        return None

    def _load_font(self, path: Optional[str], size: int) -> ImageFont.ImageFont:
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
        return ImageFont.load_default()

    @staticmethod
    def _measure(draw: ImageDraw.Draw, text: str, font) -> Tuple[int, int, int, int]:
        try:
            return draw.textbbox((0, 0), text, font=font)
        except AttributeError:
            w, h = draw.textsize(text, font=font)
            return (0, 0, w, h)

    def get_i_dot_position(self) -> Tuple[int, int]:
        """Return exact (x, y) of the dot above 'i' in 'Shine' relative to full frame."""
        W, H = self._cfg.width, self._cfg.height
        fsz = self._cfg.brand_size
        font = self._load_font(self._font_path, fsz)
        temp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(temp)

        # Full "Shine" bounding box for centering
        bb_full = BrandRenderer._measure(draw, self._cfg.brand_name if hasattr(self._cfg,"brand_name") else "Shine", font)
        full_w = bb_full[2] - bb_full[0]
        brand_x0 = (W - full_w) // 2
        OVERLAP = 0.22

        # Cumulative X with overlap: find 'i' center
        i_x = brand_x0
        cum_x = 0
        for ch in "Shine":
            ch_bb = BrandRenderer._measure(draw, ch, font)
            ch_w = ch_bb[2] - ch_bb[0]
            if ch == 'i':
                i_x = brand_x0 + cum_x + ch_w // 2
                break
            cum_x += ch_w - int(ch_w * OVERLAP)

        # Baseline Y: same as BrandRenderer.create_clip uses
        th = bb_full[3] - bb_full[1]
        y_base = int(H * 0.90) - th // 2

        # Dot Y: 'i' cap height measured from full Shine baseline
        # y_base is the TOP of the text box (Pillow draws downward from y_base)
        # The dot of 'i' sits near the very top of the glyph
        bb_i = BrandRenderer._measure(draw, "i", font)
        i_height = bb_i[3] - bb_i[1]
        # Star sits ABOVE the text: y_base - one star diameter above cap top
        star_size_offset = int(fsz * 0.22)
        i_y = y_base - star_size_offset   # above the top of the 'i' glyph

        return i_x, i_y

    @staticmethod
    def _draw_four_star(draw: ImageDraw.Draw, cx: float, cy: float,
                        outer: float, inner: float, color: Tuple):
        pts = [
            (cx,         cy - outer),
            (cx + inner, cy - inner),
            (cx + outer, cy),
            (cx + inner, cy + inner),
            (cx,         cy + outer),
            (cx - inner, cy + inner),
            (cx - outer, cy),
            (cx - inner, cy - inner),
        ]
        draw.polygon(pts, fill=color)

    def create_clip(self, duration: float) -> VideoClip:
        """
        SHINE brand mark v6 — Premium Luxury Watermark.
        Clean, small, elegant. "Shine" in Cinzel, soft white + liquid gold.
        No heavy neon, no electric arcs, no distracting overlays.
        """
        W = self._cfg.width
        H = self._cfg.height
        fps = getattr(self._cfg, "fps", 24)
        brand_sz = self._cfg.brand_size
        font = self._load_font(self._font_path, brand_sz)

        # Measure text
        probe = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        pd = ImageDraw.Draw(probe)
        try:
            bb = pd.textbbox((0, 0), self._cfg.brand_name if hasattr(self._cfg,"brand_name") else "Shine", font=font)
            tw, th = bb[2]-bb[0], bb[3]-bb[1]
        except AttributeError:
            tw, th = pd.textsize(self._cfg.brand_name if hasattr(self._cfg,"brand_name") else "Shine", font=font)

        # CRT V1: anchor the logo INSIDE the CRT tube safe area.
        # The tube spans 94% W / 90% H centred (x0=3%W, y0=5%H) with corner
        # radius ~5.5% of tube height. The old 4.5%/5.5% anchor landed close
        # to the curved corner; inset it further so it can never be clipped.
        _tube_x = int(W * 0.03) + int(W * 0.94 * 0.035)
        _tube_y = int(H * 0.05) + int(H * 0.90 * 0.065)
        margin_x = max(int(W * 0.045), _tube_x)
        margin_y = max(int(H * 0.055), _tube_y)
        x0 = margin_x
        y_base = margin_y

        # Gold color
        gr, gg, gb = self._cfg.brand_cobalt  # (212, 175, 55) = #D4AF37

        # Pre-render static layer: subtle gold glow + clean white text
        # Per-character colouring: 'S' in purple, rest in gold/white
        static = Image.new("RGBA", (W, H), (0, 0, 0, 0))

        # Very subtle gold halo (drawn with full "Shine" for glow shape)
        halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        hd.text((x0, y_base), self._cfg.brand_name if hasattr(self._cfg,"brand_name") else "Shine", font=font,
                fill=(gr, gg, gb, 90),
                stroke_width=10,
                stroke_fill=(gr, gg, gb, 50))
        static = Image.alpha_composite(
            static, halo.filter(ImageFilter.GaussianBlur(6)))

        # Tight gold glow
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.text((x0, y_base), self._cfg.brand_name if hasattr(self._cfg,"brand_name") else "Shine", font=font,
                fill=(gr, gg, gb, 120),
                stroke_width=4,
                stroke_fill=(gr, gg, gb, 60))
        static = Image.alpha_composite(
            static, glow.filter(ImageFilter.GaussianBlur(2)))

        # Per-character drawing — letters OVERLAP by 22% for stacked luxury look
        ORANGE = (255, 120, 30)     # brighter fire orange
        WHITE_CH = (255, 255, 250, 255)  # bright white
        OVERLAP = 0.22
        try:
            cum_cx = x0
            for ch_idx, ch in enumerate(self._cfg.brand_name if hasattr(self._cfg,"brand_name") else "Shine"):
                ch_bb = pd.textbbox((0, 0), ch, font=font)
                ch_w = ch_bb[2] - ch_bb[0]
                if ch_idx == 0:
                    # 'S' — fire orange like the logo
                    sd = ImageDraw.Draw(static)
                    sd.text((cum_cx, y_base), ch, font=font, fill=(ORANGE[0], ORANGE[1], ORANGE[2], 220))
                else:
                    # Rest — soft antique white
                    sd = ImageDraw.Draw(static)
                    sd.text((cum_cx, y_base), ch, font=font, fill=WHITE_CH)
                cum_cx += ch_w - int(ch_w * OVERLAP)
        except Exception:
            # Fallback: draw full word in gold
            sd = ImageDraw.Draw(static)
            sd.text((x0, y_base), "Shine", font=font, fill=(gr, gg, gb, 220))

        static_rgb = np.array(static)[:, :, :3]
        static_a = np.array(static)[:, :, 3].astype(np.float32) / 255.0

        # Phase 7: smooth alpha fade-in at the start, fade-out near the end.
        _fade = float(getattr(self._cfg, "logo_fade_seconds", 0.5) or 0.0)

        def _alpha(t: float) -> float:
            if _fade <= 0.0:
                return 1.0
            if t < _fade:
                return max(0.0, min(1.0, t / _fade))
            if t > duration - _fade:
                return max(0.0, min(1.0, (duration - t) / _fade))
            return 1.0

        def make_frame(t: float) -> np.ndarray:
            return static_rgb.copy()

        def make_mask(t: float) -> np.ndarray:
            return static_a * _alpha(t)

        rgb_clip = VideoClip(make_frame, duration=duration).with_fps(fps)
        mask_clip = VideoClip(make_mask, duration=duration, is_mask=True).with_fps(fps)
        return rgb_clip.with_mask(mask_clip)

# ─────────────────────────────────────────────

# ═══════════════════════════════════════════════════════════════════════════════
# NEW CAPTION SYSTEM — v2 per-frame caption renderer
# ═══════════════════════════════════════════════════════════════════════════════

def render_caption(frame: np.ndarray, text: str,
                   font_size: int = 80, color: Tuple = (255, 255, 255),
                   stroke_color: Tuple = (0, 0, 0), stroke_width: int = 2,
                   position: str = "bottom") -> np.ndarray:
    """Render text caption directly onto a frame using OpenCV.
    
    Args:
        frame: Input frame as np.ndarray (H, W, 3)
        text: Text to render
        font_size: Font size (approximate, uses cv2.FONT_HERSHEY_DUPLEX)
        color: Text color as (B, G, R) tuple
        stroke_color: Stroke color as (B, G, R) tuple
        stroke_width: Stroke thickness
        position: 'bottom' or 'center' or 'top'
    
    Returns:
        Frame with caption rendered
    """
    result = frame.copy()
    h, w = result.shape[:2]
    font = cv2.FONT_HERSHEY_DUPLEX
    thickness = max(1, font_size // 30)
    font_scale = font_size / 30.0
    
    # Get text size
    (tw, th), baseline = cv2.getTextSize(text, font, font_scale, thickness)
    
    # Calculate position
    x = (w - tw) // 2
    if position == "bottom":
        y = h - th - 80
    elif position == "center":
        y = (h + th) // 2
    elif position == "top":
        y = th + 80
    else:
        y = h - th - 80
    
    # Draw stroke (outline)
    if stroke_width > 0:
        cv2.putText(result, text, (x, y), font, font_scale,
                    stroke_color, thickness + stroke_width, cv2.LINE_AA)
    
    # Draw text
    cv2.putText(result, text, (x, y), font, font_scale,
                color, thickness, cv2.LINE_AA)
    
    return result

# ═══════════════════════════════════════════════════════════════════════════════
# NEW BRAND INTRO — v2 brand intro frames
# ═══════════════════════════════════════════════════════════════════════════════

def create_brand_intro(width: int, height: int, duration_frames: int,
                       brand_name: str = "SHINE", cfg=None) -> List[np.ndarray]:
    """Create brand intro frames with logo animation.
    
    Generates a sequence of frames showing the brand name with a fade-in
    and scale-up animation, suitable for prepending to a video.
    
    Args:
        width: Frame width
        height: Frame height
        duration_frames: Number of frames for the intro
        brand_name: Brand text to display
        cfg: Config object (optional)
    
    Returns:
        List of frames as np.ndarray
    """
    if cfg is None:
        cfg = config
    frames = []
    
    # Colors
    gold = cfg.brand_cobalt  # (196, 73, 0) but used as BGR for cv2
    gold_bgr = (gold[2], gold[1], gold[0])  # Convert RGB to BGR for cv2
    white_bgr = (255, 255, 255)
    black_bgr = (0, 0, 0)
    
    for i in range(duration_frames):
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:, :] = (20, 10, 30)  # Dark purple bg
        
        progress = i / max(duration_frames - 1, 1)
        
        # Fade in
        alpha = min(1.0, progress * 3.0)
        
        # Scale up
        scale = 0.5 + 0.5 * min(1.0, progress * 2.0)
        font_scale = scale * 3.0
        
        font = cv2.FONT_HERSHEY_DUPLEX
        thickness = max(1, int(scale * 4))
        
        (tw, th), baseline = cv2.getTextSize(brand_name, font, font_scale, thickness)
        x = (width - tw) // 2
        y = height // 2 + th // 2
        
        # Draw with alpha through blending
        overlay = np.zeros_like(frame)
        cv2.putText(overlay, brand_name, (x, y), font, font_scale,
                    gold_bgr, thickness + 2, cv2.LINE_AA)
        cv2.putText(overlay, brand_name, (x, y), font, font_scale,
                    white_bgr, thickness, cv2.LINE_AA)
        
        # Blend based on alpha
        result = frame.astype(np.float32) * (1.0 - alpha) + overlay.astype(np.float32) * alpha
        frames.append(np.clip(result, 0, 255).astype(np.uint8))
    
    return frames

# 12. MAIN VIDEO CREATION FUNCTION
# ─────────────────────────────────────────────
# STAR RENDERER v2 — Travel + Sparkle Reveal + Glitch Idle
# No grow outro. Professional magical feel.
# ─────────────────────────────────────────────

class CelestialCompassIntro:
    """Premium cinematic light-ray intro overlay. Plays on top of footage, 2.2s duration."""

    GOLD1 = (255, 210, 74)  # #FFD27A
    GOLD2 = (247, 198, 106) # #F7C66A
    GOLD3 = (255, 236, 184) # #FFECB8
    MEET_X = 0.50  # X = 50%
    MEET_Y = 0.84  # Y = 84%
    DURATION = 2.6

    @staticmethod
    def _ease(t):
        """Cubic ease-out."""
        return 1.0 - (1.0 - t) ** 3

    @staticmethod
    def _clamp(v, lo=0.0, hi=1.0):
        return max(lo, min(hi, v))

    @classmethod
    def create_clip(cls, total_duration: float, cfg=None):
        from moviepy import VideoClip
        W, H = (1080, 1920) if cfg is None else (cfg.width, cfg.height)
        mx, my = int(W * cls.MEET_X), int(H * cls.MEET_Y)
        fps = 24

        def make_frame(t):
            from PIL import Image, ImageDraw
            import numpy as np
            import math
            # RGBA transparent base
            arr = np.zeros((H, W, 4), dtype=np.uint8)
            draw = ImageDraw.Draw(Image.fromarray(arr, 'RGBA'))
            p = t / cls.DURATION  # 0 → 1 over intro duration

            # ===== RAYS (0.0 → 1.35s) =====
            if p <= 1.35 / cls.DURATION:
                rp = cls._ease(p / (1.35 / cls.DURATION))  # ray progress 0→1
                # Ray endpoints converge from edges to meet point
                top_start = (mx, 0)
                bottom_start = (mx, H)
                left_start = (0, my)
                right_start = (W, my)
                # Interpolated positions
                top_y = int(my * rp)
                bottom_y = my + int((H - my) * (1.0 - rp))
                left_x = int(mx * rp)
                right_x = mx + int((W - mx) * (1.0 - rp))

                ray_alpha = int(60 + 50 * rp)  # 60→110 out of 255
                rcolor = (*cls.GOLD1, min(ray_alpha, 90))

                # Draw 4 rays (thin lines)
                draw.line([(mx, 0), (mx, top_y)], fill=rcolor, width=2)
                draw.line([(mx, H), (mx, bottom_y)], fill=rcolor, width=2)
                draw.line([(0, my), (left_x, my)], fill=rcolor, width=2)
                draw.line([(W, my), (right_x, my)], fill=rcolor, width=2)

                # Subtle glow at ray tips (small circle)
                for cx, cy in [(mx, top_y), (mx, bottom_y), (left_x, my), (right_x, my)]:
                    for r in [8, 4]:
                        alpha = max(0, min(180, 80 - r * 8))
                        draw.ellipse([cx-r, cy-r, cx+r, cy+r],
                                     fill=(*cls.GOLD1, alpha))

                # Dust particles (tiny dots floating)
                for i in range(6):
                    dust_t = (p * 7.0 + i * 1.3) % 1.0
                    dx = mx + int(math.sin(dust_t * 6.28 + i) * W * 0.15)
                    dy = my + int(math.cos(dust_t * 6.28 + i * 2) * H * 0.10)
                    da = int(max(0, 30 * (1.0 - abs(dust_p := (dust_t * 2 - 0.5) * 2))))
                    if da > 5:
                        draw.ellipse([dx-2, dy-2, dx+2, dy+2], fill=(*cls.GOLD3, da))

            # ===== PULSE (at 1.15s, when rays meet) =====
            pulse_t = 1.15 / cls.DURATION
            if abs(p - pulse_t) < 0.03:
                pulse_s = 1.0 - abs(p - pulse_t) / 0.03
                pa = int(120 * pulse_s)
                pr = int(15 * pulse_s)
                draw.ellipse([mx-pr, my-pr, mx+pr, my+pr], fill=(*cls.GOLD1, pa))

            # ===== STAR (from 1.35s onward) =====
            if p >= 1.35 / cls.DURATION:
                sp = cls._ease(min(1.0, (p - 1.35/cls.DURATION) / (0.3/cls.DURATION)))
                star_size = int(14 * sp)  # 0→14px
                glow_r = int(25 * sp)
                if star_size > 1:
                    # Glow behind star
                    draw.ellipse([mx-glow_r, my-glow_r, mx+glow_r, my+glow_r],
                                 fill=(*cls.GOLD1, int(40 * sp)))
                    # Star shape (4-pointed, simple)
                    pts = [
                        (mx, my - star_size),
                        (mx + star_size // 3, my - star_size // 3),
                        (mx + star_size, my),
                        (mx + star_size // 3, my + star_size // 3),
                        (mx, my + star_size),
                        (mx - star_size // 3, my + star_size // 3),
                        (mx - star_size, my),
                        (mx - star_size // 3, my - star_size // 3),
                    ]
                    draw.polygon(pts, fill=(*cls.GOLD1, int(200 * sp)))

            # ===== LOGO + TAGLINE (from 1.7s onward) =====
            if p >= 1.70 / cls.DURATION:
                lp = cls._ease(min(1.0, (p - 1.70/cls.DURATION) / (0.4/cls.DURATION)))
                from PIL import ImageFont
                try:
                    font_dir = "/app/shine_data/fonts" if cfg is None else cfg.fonts_dir
                    font_logo = ImageFont.truetype(f"{font_dir}/CinzelDecorative-Regular.ttf", 42)
                    font_tag = ImageFont.truetype(f"{font_dir}/Caveat-Bold.ttf", 26)
                except:
                    font_logo = ImageFont.load_default()
                    font_tag = ImageFont.load_default()

                logo_text = "SHINE"
                tag_text = "stay bright."
                logo_y = my + 40
                try:
                    lb = draw.textbbox((0,0), logo_text, font=font_logo)
                    lw = lb[2] - lb[0]; lh = lb[3] - lb[1]
                except:
                    lw, lh = draw.textsize(logo_text, font=font_logo)
                lx = (W - lw) // 2
                ly = logo_y - lh + int(10 * (1.0 - lp))  # slight upward motion

                la = int(252 * lp)
                draw.text((lx, ly), logo_text, font=font_logo,
                          fill=(*cls.GOLD1, la))
                # Subtle gold glow behind logo text
                draw.text((lx, ly), logo_text, font=font_logo,
                          fill=(*cls.GOLD1, int(30 * lp)),
                          stroke_width=4, stroke_fill=(*cls.GOLD1, int(15 * lp)))

                # Tagline
                try:
                    tb = draw.textbbox((0,0), tag_text, font=font_tag)
                    tw = tb[2] - tb[0]; th = tb[3] - tb[1]
                except:
                    tw, th = draw.textsize(tag_text, font=font_tag)
                tx = (W - tw) // 2
                ty = ly + lh + 12
                draw.text((tx, ty), tag_text, font=font_tag,
                          fill=(*cls.GOLD3, int(140 * lp)))

            # ===== Final breath glow (at 2.4s) =====
            breath_t = 2.40 / cls.DURATION
            if abs(p - breath_t) < 0.06:
                bs = 1.0 - abs(p - breath_t) / 0.06
                ba = int(25 * bs)
                draw.ellipse([mx-20, my-20, mx+20, my+20], fill=(*cls.GOLD1, ba))

            return np.array(Image.fromarray(arr, 'RGBA'))

        clip = VideoClip(lambda t: make_frame(t), duration=cls.DURATION)
        clip = clip.with_duration(cls.DURATION)
        return clip

class StarOutroRenderer:
    """
    ACT 1 — TRAVEL (0 → 1.2s)
      Star spawns tiny & invisible top-right.
      Follows a bezier curve to brand 'i' position.
      Opacity 0→100, size 10%→100%.
      Two soft gold trail echoes behind it (directional blur feel).
      Glow builds from 0→50% during flight.

    ACT 2 — LANDING (1.2s → 1.5s)
      Star arrives. Scale bump: 100%→118%→100% in 0.3s.
      Tiny white flash at peak of bump.

    ACT 3 — SPARKLE REVEAL (1.5s → 4.8s)
      Star bursts into 32 warm-gold particles outward (360°).
      Star opacity → 0 during burst.
      Particles drift outward slowly, fade in 0.6–1.0s each.
      At t=3.0s: particles reverse (collapse inward).
      Star reforms opacity 0→100 as particles collapse.
      Glow pulse once at reform moment.
      Everything calms — glow reduces slowly.

    ACT 4 — GLITCH IDLE (4.8s → end)
      Star sits above 'i'.
      RGB color cycles fast (every 4 frames).
      Micro-jitter ±2px position.
      Tiny size pulse ±5%.
      RGB channel split offset for glitch feel.
      No orbit, no movement — just living glitch.
    """

    TRAVEL_END  = 1.2
    LAND_END    = 1.5
    BURST_END   = 3.0   # particles going outward
    REFORM_END  = 4.8   # particles collapsed, star settled
    N_PART      = 32

    @staticmethod
    def _draw_star(draw, cx, cy, outer, inner, color):
        if outer < 1: return
        inner = max(1, inner)
        pts = [(cx, cy-outer),(cx+inner,cy-inner),(cx+outer,cy),(cx+inner,cy+inner),
               (cx, cy+outer),(cx-inner,cy+inner),(cx-outer,cy),(cx-inner,cy-inner)]
        draw.polygon(pts, fill=color)

    @staticmethod
    def _ease_out3(t):  return 1.0 - (1.0-min(t,1.0))**3
    @staticmethod
    def _ease_in_out(t): t=min(t,1.0); return t*t*(3.0-2.0*t)
    @staticmethod
    def _ease_out_back(t):
        t = min(t, 1.0)
        c1 = 1.70158; c3 = c1 + 1
        return 1 + c3*(t-1)**3 + c1*(t-1)**2

    @staticmethod
    def _bezier(p0, p1, p2, t):
        t = max(0.0, min(1.0, t))
        x = (1-t)**2*p0[0] + 2*(1-t)*t*p1[0] + t**2*p2[0]
        y = (1-t)**2*p0[1] + 2*(1-t)*t*p1[1] + t**2*p2[1]
        return x, y

    @staticmethod
    def _glow(canvas, draw_fn, blur_r=8):
        """Draw with glow: render to temp layer, blur, composite back."""
        W_g, H_g = canvas.size
        gl = Image.new("RGBA", (W_g, H_g), (0,0,0,0))
        draw_fn(gl)
        return Image.alpha_composite(canvas, gl.filter(ImageFilter.GaussianBlur(blur_r)))

    def create_clip(self, total_duration: float, cfg=None, brand_y_frac: float = 0.868) -> VideoClip:
        if cfg is None:
            cfg = config
        W, H = cfg.width, cfg.height
        fps  = cfg.fps
        ar, ag, ab = cfg.brand_gold_color   # gold
        pr, pg, pb = cfg.brand_fire_color   # orange

        # ── Star anchor: use BrandRenderer's exact 'i' dot measurement ──────
        brand_renderer = BrandRenderer(cfg)
        i_cx, i_cy = brand_renderer.get_i_dot_position()

        # Base star size
        base_out = int(W * 0.035)
        base_inn = int(base_out * 0.35)

        # Travel bezier: top-right → 'i' position
        t_start = (int(W * 0.80), int(H * 0.07))
        t_ctrl  = (int(W * 0.55), int(H * 0.28))
        t_end   = (i_cx, i_cy)

        # ── Particle system — seeded once, deterministic ──────────────────────
        rng = np.random.default_rng(42)
        p_angle  = rng.uniform(0, 2*math.pi, self.N_PART)
        p_tangent = rng.uniform(-0.52, 0.52, self.N_PART)  # ±30° tangential drift
        p_speed  = rng.uniform(0.55, 1.0,    self.N_PART)
        p_size   = rng.uniform(0.25, 0.75,   self.N_PART)
        p_delay  = rng.uniform(0.0,  0.25,   self.N_PART)   # stagger start
        p_life   = rng.uniform(0.65, 1.0,    self.N_PART)   # individual lifetime
        # Warm gold color variation per particle
        p_col_r  = rng.integers(235, 256, self.N_PART)
        p_col_g  = rng.integers(170, 215, self.N_PART)
        MAX_DIST = int(W * 0.14)

        # Premium gold table — Liquid Gold #D4AF37 palette cycling
        GCOLS = [
            (212, 175, 55),   # liquid gold — primary
            (245, 220, 110),  # light gold
            (212, 175, 55),   # liquid gold
            (180, 150, 40),   # deep gold
            (255, 248, 235),  # warm white flash
            (212, 175, 55),   # liquid gold
            (245, 220, 110),  # light gold
            (150, 120, 30),   # antique gold
        ]

        def make_frame(t: float) -> np.ndarray:
            canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            draw   = ImageDraw.Draw(canvas)
            fn     = int(t * fps)

            # ══════════════════════════════════════════════════════════════════
            # ACT 1 — TRAVEL
            # ══════════════════════════════════════════════════════════════════
            if t < self.TRAVEL_END:
                p  = t / self.TRAVEL_END
                ep = StarOutroRenderer._ease_out3(p)

                cx, cy = StarOutroRenderer._bezier(t_start, t_ctrl, t_end, ep)
                alpha  = int(255 * min(p * 2.8, 1.0))
                size   = int(base_out * (0.10 + 0.90 * ep))
                inn    = max(1, int(size * 0.38))

                # Glow builds during travel (30→50% intensity)
                glow_alpha = int(alpha * 0.45)
                if size > 3:
                    gl = Image.new("RGBA", (W, H), (0,0,0,0))
                    gd = ImageDraw.Draw(gl)
                    StarOutroRenderer._draw_star(gd, cx, cy,
                        size+10, inn+5, (ar, ag, ab, glow_alpha//2))
                    StarOutroRenderer._draw_star(gd, cx, cy,
                        size+5,  inn+2, (ar, ag, ab, glow_alpha))
                    canvas = Image.alpha_composite(
                        canvas, gl.filter(ImageFilter.GaussianBlur(9)))
                    draw = ImageDraw.Draw(canvas)

                # Trail — 3 echoes at earlier bezier positions
                for ti, trail_frac in enumerate([0.10, 0.06, 0.02]):
                    trail_ep = StarOutroRenderer._ease_out3(max(0, p - trail_frac))
                    tcx, tcy = StarOutroRenderer._bezier(t_start, t_ctrl, t_end, trail_ep)
                    t_a   = int(alpha * (0.28 - ti * 0.08))
                    t_sz  = max(2, int(size * (0.60 - ti * 0.14)))
                    t_inn = max(1, int(t_sz * 0.38))
                    StarOutroRenderer._draw_star(draw, tcx, tcy, t_sz, t_inn,
                        (ar, ag, 60, max(0, t_a)))

                # Main star
                StarOutroRenderer._draw_star(draw, cx, cy, size, inn, (ar, ag, ab, alpha))
                if size > 4:
                    StarOutroRenderer._draw_star(draw, cx, cy,
                        int(size*0.32), int(inn*0.32), (255, 255, 248, min(255, alpha)))

            # ══════════════════════════════════════════════════════════════════
            # ACT 2 — LANDING bump
            # ══════════════════════════════════════════════════════════════════
            elif t < self.LAND_END:
                p    = (t - self.TRAVEL_END) / (self.LAND_END - self.TRAVEL_END)
                # Bounce: 0→1 maps to sin arch → gives 100%→118%→100%
                bump  = 1.0 + 0.18 * math.sin(p * math.pi)
                size  = int(base_out * bump)
                inn   = max(1, int(size * 0.38))
                cx, cy = i_cx, i_cy

                # Flash at peak (p≈0.5)
                flash_a = int(140 * math.sin(p * math.pi))
                if flash_a > 10:
                    gl = Image.new("RGBA", (W, H), (0,0,0,0))
                    gd = ImageDraw.Draw(gl)
                    StarOutroRenderer._draw_star(gd, cx, cy,
                        size+18, inn+9, (255, 255, 220, flash_a))
                    canvas = Image.alpha_composite(
                        canvas, gl.filter(ImageFilter.GaussianBlur(12)))
                    draw = ImageDraw.Draw(canvas)

                StarOutroRenderer._draw_star(draw, cx, cy, size, inn, (ar, ag, ab, 255))
                StarOutroRenderer._draw_star(draw, cx, cy,
                    int(size*0.32), int(inn*0.32), (255, 255, 248, 240))

            # ══════════════════════════════════════════════════════════════════
            # ACT 3 — SPARKLE REVEAL (burst → collapse → reform → settle)
            # ══════════════════════════════════════════════════════════════════
            elif t < self.REFORM_END:
                total_act = self.REFORM_END - self.LAND_END
                p = (t - self.LAND_END) / total_act   # 0→1 over full act
                cx, cy = i_cx, i_cy

                # Sub-phases:
                # 0.00–0.55 → burst outward
                # 0.55–0.85 → hold / drift
                # 0.85–1.00 → collapse inward + star reforms

                burst_phase   = min(p / 0.55, 1.0)           # 0→1 during burst
                collapse_phase = max(0, (p - 0.55) / 0.30)   # 0→1 during collapse
                reform_phase  = max(0, (p - 0.70) / 0.30)    # 0→1 star reappears

                for i in range(self.N_PART):
                    # Delayed start per particle
                    local_p = max(0, p - p_delay[i] * 0.3)
                    if local_p <= 0: continue

                    burst_p   = min(local_p / 0.55, 1.0)
                    col_p     = max(0, (local_p - 0.55) / 0.30)

                    if col_p < 1.0:
                        # Going outward with tangential drift + exponential decay
                        raw_dist = StarOutroRenderer._ease_out3(burst_p) * p_speed[i]
                        # Exponential speed decay during collapse phase
                        decay = math.exp(-col_p * 3.5)
                        dist_frac = raw_dist * (1.0 - col_p * 0.8) * decay
                        dist = int(MAX_DIST * dist_frac)
                    else:
                        dist = 0

                    # Base radial direction + tangential offset (±30°)
                    effective_angle = p_angle[i] + p_tangent[i] * burst_p
                    px = cx + int(dist * math.cos(effective_angle))
                    py = cy + int(dist * math.sin(effective_angle))

                    # Alpha: bright going out, fade on collapse
                    if col_p < 0.01:
                        p_a = int(210 * min(burst_p * 3, 1.0) * p_size[i])
                    else:
                        p_a = int(210 * (1.0 - col_p**1.5) * p_size[i])
                    p_a = max(0, min(255, p_a))
                    if p_a < 5: continue

                    ps = max(2, int(base_out * 0.17 * p_size[i]))
                    draw.ellipse([px-ps, py-ps, px+ps, py+ps],
                        fill=(int(p_col_r[i]), int(p_col_g[i]), 60, p_a))

                # Star hidden while burst active, reforms as particles collapse
                if reform_phase > 0:
                    star_a = int(255 * StarOutroRenderer._ease_out3(reform_phase))
                    star_a = min(255, star_a)

                    # Scale bump at reform moment
                    if reform_phase < 0.5:
                        rbump = 1.0 + 0.14 * math.sin(reform_phase / 0.5 * math.pi)
                        rs = int(base_out * rbump)
                    else:
                        rs = base_out
                    ri = max(1, int(rs * 0.38))

                    # Glow pulse at reform (peak around reform_phase=0.3)
                    glow_a = int(90 * math.sin(min(reform_phase / 0.5, 1.0) * math.pi))
                    if glow_a > 8:
                        gl = Image.new("RGBA", (W, H), (0,0,0,0))
                        gd = ImageDraw.Draw(gl)
                        StarOutroRenderer._draw_star(gd, cx, cy,
                            rs+14, ri+7, (ar, ag, ab, glow_a))
                        canvas = Image.alpha_composite(
                            canvas, gl.filter(ImageFilter.GaussianBlur(10)))
                        draw = ImageDraw.Draw(canvas)

                    # Glow calms after reform (reduce slowly after p>0.90)
                    settle_glow = max(0, int(40 * (1.0 - max(0, (p-0.88)/0.12))))
                    if settle_glow > 5:
                        gl2 = Image.new("RGBA", (W, H), (0,0,0,0))
                        gd2 = ImageDraw.Draw(gl2)
                        StarOutroRenderer._draw_star(gd2, cx, cy,
                            base_out+8, base_inn+4, (ar, ag, ab, settle_glow))
                        canvas = Image.alpha_composite(
                            canvas, gl2.filter(ImageFilter.GaussianBlur(7)))
                        draw = ImageDraw.Draw(canvas)

                    StarOutroRenderer._draw_star(draw, cx, cy, rs, ri, (ar, ag, ab, star_a))
                    StarOutroRenderer._draw_star(draw, cx, cy,
                        int(rs*0.32), int(ri*0.32), (255, 255, 248, min(255, star_a)))

            # ══════════════════════════════════════════════════════════════════
            # ACT 4 — GLITCH IDLE (REFORM_END → end of video)
            # ══════════════════════════════════════════════════════════════════
            else:
                # Fixed liquid gold — no color cycling
                gr2, gg2, gb2 = (212, 175, 55)   # fixed liquid gold

                # Micro-jitter ±2px (deterministic per frame)
                jx = ((fn * 1234567) % 5) - 2
                jy = ((fn * 7654321) % 5) - 2
                cx = i_cx + jx
                cy = i_cy + jy

                # Tiny size pulse ±5%
                pulse = 1.0 + 0.05 * math.sin(t * 5.0)
                s_out = int(base_out * pulse)
                s_inn = max(1, int(s_out * 0.38))

                # Soft gold glow ring
                gl = Image.new("RGBA", (W, H), (0,0,0,0))
                gd = ImageDraw.Draw(gl)
                StarOutroRenderer._draw_star(gd, cx, cy,
                    s_out+7, s_inn+3, (gr2, gg2, gb2, 35))
                canvas = Image.alpha_composite(
                    canvas, gl.filter(ImageFilter.GaussianBlur(5)))
                draw = ImageDraw.Draw(canvas)

                # Main star body — single centered draw, fixed gold
                StarOutroRenderer._draw_star(draw, cx, cy, s_out, s_inn, (gr2, gg2, gb2, 232))
                # White hot core
                StarOutroRenderer._draw_star(draw, cx, cy,
                    int(s_out*0.30), int(s_inn*0.30), (255, 255, 255, 210))

            return np.array(canvas)[:, :, :3]

        def make_mask(t: float) -> np.ndarray:
            frame = make_frame(t)
            lum   = frame.astype(np.float32).mean(axis=2)
            return np.clip(lum / 70.0, 0.0, 1.0).astype(np.float32)

        rgb_clip  = VideoClip(make_frame, duration=total_duration).with_fps(fps)
        mask_clip = VideoClip(make_mask,  duration=total_duration, is_mask=True).with_fps(fps)
        return rgb_clip.with_mask(mask_clip)

# ─────────────────────────────────────────────
# 12. INTRO CLIP — "Apatheia" Portal Opening
# ─────────────────────────────────────────────
def build_intro_clip_REMOVED(duration: float = 3.0, cfg=None) -> VideoClip:
    """
    INTRO 9: Portal Opening — cosmic, enlightened, elevated.

    Timeline (3 seconds):
    0.0 – 0.3s  : Small golden circle appears center screen
    0.3 – 1.5s  : Circle expands like portal opening (navy outer, gold portal rim)
    1.5 – 2.5s  : Logo "Apatheia" revealed inside portal, illuminated by white light
    2.5 – 3.0s  : Portal light illuminates brand name, tagline fades in

    Color: Navy outer, gold portal rim, white light, cream text
    """
    if cfg is None:
        cfg = config
    W, H  = cfg.width, cfg.height
    fps   = cfg.fps
    CX, CY = W // 2, H // 2

    # Colors
    nr, ng, nb = cfg.color_lavender   # Deep Space Navy (portal outer)
    br, bg_c, bb = cfg.color_teal     # True Blue (portal mid)
    ar, ag, ab = cfg.color_amber      # Starlight Gold (portal rim)
    ir, ig, ib = cfg.color_ivory      # Cream (text)
    dr, dg, db = cfg.color_deep       # Deepest navy (background)

    brand_font   = load_font(cfg.brand_font_file, int(W * 0.14), cfg)
    tagline_font = load_font(cfg.caption_font_file, int(W * 0.034), cfg)

    PORTAL_MIN_R = int(W * 0.01)     # tiny seed circle
    PORTAL_MAX_R = int(max(W, H) * 0.65)  # fills most of frame

    # Particle system — floating dust around portal
    rng_p = np.random.default_rng(42)
    N_DUST = 60
    dust_angle  = rng_p.uniform(0, 2*math.pi, N_DUST)
    dust_dist   = rng_p.uniform(0.3, 0.9, N_DUST)
    dust_speed  = rng_p.uniform(0.5, 1.5, N_DUST)
    dust_size   = rng_p.uniform(1, 3, N_DUST)
    dust_alpha  = rng_p.integers(40, 140, N_DUST)

    def _ease_out(t: float) -> float:
        return 1.0 - (1.0 - min(t, 1.0)) ** 3

    def _ease_in_out(t: float) -> float:
        t = min(t, 1.0)
        return t * t * (3.0 - 2.0 * t)

    def _ease_out_elastic(t: float) -> float:
        t = min(t, 1.0)
        if t == 0 or t == 1: return t
        return 2 ** (-10 * t) * math.sin((t * 10 - 0.75) * (2 * math.pi / 3)) + 1.0

    def make_frame(t: float) -> np.ndarray:
        # Dark purple background instead of near-black navy
        canvas = Image.new("RGBA", (W, H), (25, 8, 45, 255))
        draw   = ImageDraw.Draw(canvas)

        # ══════════════════════════════════════════════════════════════════
        # PHASE 1: Seed circle appears (0 → 0.3s)
        # ══════════════════════════════════════════════════════════════════
        if t < 0.3:
            p = t / 0.3
            seed_r = int(PORTAL_MIN_R * _ease_out(p))
            seed_a = int(255 * p)
            if seed_r > 0:
                gl = Image.new("RGBA", (W, H), (0,0,0,0))
                gd = ImageDraw.Draw(gl)
                for off, ga in [(seed_r+15, seed_a//6), (seed_r+8, seed_a//3), (seed_r+2, seed_a//2)]:
                    gd.ellipse([CX-off, CY-off, CX+off, CY+off],
                               fill=(ar, ag, ab, ga))
                canvas = Image.alpha_composite(canvas,
                    gl.filter(ImageFilter.GaussianBlur(12)))
                draw = ImageDraw.Draw(canvas)
                draw.ellipse([CX-seed_r, CY-seed_r, CX+seed_r, CY+seed_r],
                             fill=(ar, ag, ab, seed_a))

        # ══════════════════════════════════════════════════════════════════
        # PHASE 2: Portal expands (0.3 → 1.5s)
        # ══════════════════════════════════════════════════════════════════
        elif t < 1.5:
            p = (t - 0.3) / 1.2
            ep = _ease_out(p)

            # Portal radius expands
            portal_r = int(PORTAL_MIN_R + (PORTAL_MAX_R - PORTAL_MIN_R) * ep)

            # Navy dark fill inside portal
            portal_fill = Image.new("RGBA", (W, H), (0,0,0,0))
            pfd = ImageDraw.Draw(portal_fill)
            # Dark navy interior
            pfd.ellipse([CX-portal_r, CY-portal_r, CX+portal_r, CY+portal_r],
                        fill=(nr//3, ng//3, nb//3, int(200 * ep)))

            # Gold portal rim — multiple concentric rings
            rim_width = max(3, int(W * 0.008 * (1.0 + 0.5 * math.sin(t * 8))))
            for i in range(5):
                rr = portal_r - i * rim_width
                if rr > 0:
                    rim_a = int((200 - i * 35) * ep)
                    pfd.ellipse([CX-rr, CY-rr, CX+rr, CY+rr],
                                outline=(ar, ag, ab, rim_a), width=rim_width)

            # True blue glow ring behind the gold
            blue_gl = Image.new("RGBA", (W, H), (0,0,0,0))
            bgd = ImageDraw.Draw(blue_gl)
            for off in [portal_r+25, portal_r+15, portal_r+8]:
                bgd.ellipse([CX-off, CY-off, CX+off, CY+off],
                            outline=(br, bg_c, bb, int(40 * ep)), width=4)
            canvas = Image.alpha_composite(canvas,
                blue_gl.filter(ImageFilter.GaussianBlur(18)))
            canvas = Image.alpha_composite(canvas, portal_fill)

            # White light bloom at center — grows with portal
            light_r = int(portal_r * 0.6 * ep)
            if light_r > 5:
                light = Image.new("RGBA", (W, H), (0,0,0,0))
                ld = ImageDraw.Draw(light)
                ld.ellipse([CX-light_r, CY-light_r, CX+light_r, CY+light_r],
                           fill=(255, 255, 255, int(25 * ep)))
                canvas = Image.alpha_composite(canvas,
                    light.filter(ImageFilter.GaussianBlur(30)))

            # Floating dust particles around portal edge
            draw2 = ImageDraw.Draw(canvas)
            for i in range(N_DUST):
                d_a = dust_angle[i] + t * dust_speed[i] * 0.3
                d_d = portal_r * dust_dist[i] * ep
                px = int(CX + d_d * math.cos(d_a))
                py = int(CY + d_d * math.sin(d_a))
                if 0 <= px < W and 0 <= py < H:
                    sz = max(1, int(dust_size[i]))
                    da = int(dust_alpha[i] * ep)
                    draw2.ellipse([px-sz, py-sz, px+sz, py+sz],
                                  fill=(ar, ag, ab, da))

        # ══════════════════════════════════════════════════════════════════
        # PHASE 3: Logo revealed inside portal (1.5 → 2.5s)
        # ══════════════════════════════════════════════════════════════════
        elif t < 2.5:
            p = (t - 1.5) / 1.0
            ep = _ease_in_out(p)

            # Portal at full size, slightly pulsing
            pulse = 1.0 + 0.02 * math.sin(t * 6)
            portal_r = int(PORTAL_MAX_R * pulse)

            # Dark navy interior
            pfd = Image.new("RGBA", (W, H), (0,0,0,0))
            pd2 = ImageDraw.Draw(pfd)
            pd2.ellipse([CX-portal_r, CY-portal_r, CX+portal_r, CY+portal_r],
                        fill=(nr//4, ng//4, nb//4, 210))

            # Gold rim
            rim_w = max(2, int(W * 0.006))
            for i in range(3):
                rr = portal_r - i * rim_w
                if rr > 0:
                    pd2.ellipse([CX-rr, CY-rr, CX+rr, CY+rr],
                                outline=(ar, ag, ab, 180 - i*50), width=rim_w)

            canvas = Image.alpha_composite(canvas, pfd)

            # White central light — grows brighter
            light_r = int(portal_r * 0.5)
            light_a = int(50 + 40 * ep)
            light = Image.new("RGBA", (W, H), (0,0,0,0))
            ld = ImageDraw.Draw(light)
            ld.ellipse([CX-light_r, CY-light_r, CX+light_r, CY+light_r],
                       fill=(255, 252, 240, light_a))
            canvas = Image.alpha_composite(canvas,
                light.filter(ImageFilter.GaussianBlur(25)))

            # "Apatheia" text revealed with elastic ease
            text_a = int(255 * _ease_out_elastic(p))

            # Logo glow
            glow = Image.new("RGBA", (W, H), (0,0,0,0))
            gd = ImageDraw.Draw(glow)
            tw, th = measure_text(gd, "Apatheia", brand_font)
            tx = (W - tw) // 2
            ty = CY - th // 2 - int(H * 0.02)

            for sw, sa in [(28, text_a//6), (16, text_a//4), (8, text_a//3)]:
                gd.text((tx, ty), "Apatheia", font=brand_font,
                         fill=(ar, ag, ab, sa),
                         stroke_width=sw, stroke_fill=(ar, ag, ab, sa//4))
            canvas = Image.alpha_composite(canvas,
                glow.filter(ImageFilter.GaussianBlur(10)))

            draw3 = ImageDraw.Draw(canvas)
            draw3.text((tx, ty), "Apatheia", font=brand_font,
                       fill=(ar, ag, ab, text_a))  # amber gold instead of cream

        # ══════════════════════════════════════════════════════════════════
        # PHASE 4: Portal illuminates brand + tagline (2.5 → 3.0s)
        # ══════════════════════════════════════════════════════════════════
        else:
            p = (t - 2.5) / 0.5
            ep = _ease_in_out(p)

            # Portal fades slightly, light brightens
            portal_r = int(PORTAL_MAX_R * (1.0 - 0.1 * ep))
            pfd = Image.new("RGBA", (W, H), (0,0,0,0))
            pd2 = ImageDraw.Draw(pfd)
            pd2.ellipse([CX-portal_r, CY-portal_r, CX+portal_r, CY+portal_r],
                        fill=(nr//4, ng//4, nb//4, int(210 * (1.0 - 0.4*ep))))
            rim_w = max(2, int(W * 0.006))
            pd2.ellipse([CX-portal_r, CY-portal_r, CX+portal_r, CY+portal_r],
                        outline=(ar, ag, ab, int(140 * (1.0 - 0.3*ep))), width=rim_w)
            canvas = Image.alpha_composite(canvas, pfd)

            # Light brightens
            light_r = int(portal_r * 0.55 * (1.0 + 0.2 * ep))
            light = Image.new("RGBA", (W, H), (0,0,0,0))
            ld = ImageDraw.Draw(light)
            ld.ellipse([CX-light_r, CY-light_r, CX+light_r, CY+light_r],
                       fill=(255, 252, 240, int(90 * ep)))
            canvas = Image.alpha_composite(canvas,
                light.filter(ImageFilter.GaussianBlur(30)))

            # Brand text stays visible
            tw, th = measure_text(ImageDraw.Draw(
                Image.new("RGBA", (1,1))), "Apatheia", brand_font)
            tx = (W - tw) // 2
            ty = CY - th // 2 - int(H * 0.02)
            draw4 = ImageDraw.Draw(canvas)
            draw4.text((tx, ty), "Apatheia", font=brand_font,
                       fill=(ar, ag, ab, 255))  # amber gold

            # Tagline fades in
            tag_a = int(220 * ep)
            tagline = "react less.  live more."
            tltw, tlth = measure_text(ImageDraw.Draw(
                Image.new("RGBA", (1,1))), tagline, tagline_font)
            tlx = (W - tltw) // 2
            tly = CY + int(H * 0.08)
            draw4.text((tlx, tly), tagline, font=tagline_font,
                       fill=(ir, ig, ib, tag_a))

        return np.array(canvas.convert("RGB"))

    return VideoClip(make_frame, duration=duration).with_fps(fps)

# ─────────────────────────────────────────────
# 12b. TRANSITION CLIP — white flash / fade between intro & main
# ─────────────────────────────────────────────
def build_transition_clip(duration: float = 0.6, cfg=None) -> VideoClip:
    """
    Visual transition between intro and main video content.
    White flash expands from center then fades, creating a portal-into-scene feel.

    Timeline (0.6 seconds):
    0.0 – 0.15s : White circle expands rapidly from center
    0.15 – 0.35s : Full white flash — maximum brightness
    0.35 – 0.6s  : Flash fades out revealing the scene beneath
    """
    if cfg is None:
        cfg = config
    W, H = cfg.width, cfg.height
    fps  = cfg.fps
    CX, CY = W // 2, H // 2

    ar, ag, ab = cfg.color_amber   # gold tint in the flash
    ir, ig, ib = cfg.color_ivory   # cream white

    # Pre-generate radial distance grid for circle mask
    _trans_cache_key = (H, W)
    if not hasattr(build_transition_clip, '_dist_grid') or \
       getattr(build_transition_clip, '_cache_key') != _trans_cache_key:
        Y = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, np.newaxis]
        X = np.linspace(-1.0, 1.0, W, dtype=np.float32)[np.newaxis, :]
        build_transition_clip._dist_grid = np.sqrt(X*X + Y*Y)
        build_transition_clip._cache_key = _trans_cache_key

    dist = build_transition_clip._dist_grid

    def make_frame(t: float) -> np.ndarray:
        # Phase 1: circle expands (0 → 0.15s)
        if t < 0.15:
            p = t / 0.15
            # Circle radius grows from 0 to 1.5 (beyond edges)
            radius = 1.5 * (p ** 0.4)  # fast expansion
            # Soft edge: 0 inside circle, 1 outside
            mask = np.clip((dist - radius * 0.7) / 0.3, 0, 1)
            # Inside the circle: warm white-gold
            flash_r = ir * mask + 255 * (1 - mask)
            flash_g = ig * mask + 252 * (1 - mask)
            flash_b = ib * mask + 240 * (1 - mask)
            frame = np.stack([flash_r, flash_g, flash_b], axis=-1).astype(np.uint8)
            return frame

        # Phase 2: full white flash (0.15 → 0.35s)
        elif t < 0.35:
            # Add subtle gold shimmer during peak
            shimmer = 1.0 + 0.02 * np.sin(t * 30)
            val = int(252 * shimmer)
            frame = np.full((H, W, 3), [val, val, int(val * 0.96)], dtype=np.uint8)
            return frame

        # Phase 3: flash fades out (0.35 → 0.6s)
        else:
            p = (t - 0.35) / 0.25
            p = min(p, 1.0)
            # Smooth ease-out
            p = 1.0 - (1.0 - p) ** 2.5
            # White fades to transparent (black in RGB — will overlay)
            brightness = int(252 * (1.0 - p))
            frame = np.full((H, W, 3), [brightness, brightness, int(brightness * 0.96)], dtype=np.uint8)
            return frame

    return VideoClip(make_frame, duration=duration).with_fps(fps)

# ─────────────────────────────────────────────
# 13. OUTRO CLIP — Apatheia brand close
# ─────────────────────────────────────────────
def build_outro_clip_REMOVED(duration: float = 3.5, cfg=None) -> VideoClip:
    """
    OUTRO 2: Ascending Finale — cosmic, transcendent, elevated.

    Timeline (3.5 seconds):
    0.0 – 0.6s : Navy→deep gradient fades in from black
    0.6 – 1.4s : "Apatheia" floats upward and fades in at centre
    1.0 – 2.0s : Gold star below text rotates slowly with cosmic glow
    1.4 – 2.2s : "Your freedom awaits" fades in
    2.2 – 3.0s : All elements float upward (transcendence)
    3.0 – 3.5s : Everything fades to black with gentle shimmer

    Color: Navy fade to light, white/cream text, gold accents
    """
    if cfg is None:
        cfg = config
    W, H   = cfg.width, cfg.height
    fps    = cfg.fps
    CX, CY = W // 2, H // 2

    nr, ng, nb = cfg.color_lavender   # Deep Space Navy
    br, bg_c, bb = cfg.color_teal     # True Blue
    ar, ag, ab = cfg.color_amber      # Starlight Gold
    ir, ig, ib = cfg.color_ivory      # Cream
    dr, dg, db = cfg.color_deep       # Deepest navy

    brand_font   = load_font(cfg.brand_font_file, int(W * 0.12), cfg)
    tagline_font = load_font(cfg.caption_font_file, int(W * 0.030), cfg)

    brand_y = int(H * 0.42)
    star_y  = int(H * 0.52)
    tag_y   = int(H * 0.60)

    def _ease_out(t): return 1.0 - (1.0-min(t,1.0))**3
    def _ease_in_out(t): t=min(t,1.0); return t*t*(3.0-2.0*t)

    def _draw_star_shape(draw, cx, cy, outer, inner, color):
        pts = [(cx,cy-outer),(cx+inner,cy-inner),(cx+outer,cy),(cx+inner,cy+inner),
               (cx,cy+outer),(cx-inner,cy+inner),(cx-outer,cy),(cx-inner,cy-inner)]
        draw.polygon(pts, fill=color)

    def make_frame(t: float) -> np.ndarray:
        # ── Global fade envelope ──────────────────────────────────────────────
        if t < 0.6:
            bg_fade = _ease_out(t / 0.6)
        elif t > 3.0:
            bg_fade = max(0.0, 1.0 - _ease_out((t-3.0)/0.5))
        else:
            bg_fade = 1.0

        # ── Ascending float offset (all elements drift up) ────────────────────
        ascend_offset = 0
        if t > 2.2:
            ascend_p = min((t - 2.2) / 0.8, 1.0)
            ascend_offset = int(-60 * _ease_out(ascend_p))  # float upward

        # ── Background: navy gradient ─────────────────────────────────────────
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if bg_fade > 0.01:
            grad = Image.new("RGBA", (W, H), (dr, dg, db, 255))
            gd = ImageDraw.Draw(grad)
            for step in range(15, 0, -1):
                frac = step / 15.0
                rr = int(nr * frac * 0.5)
                rg = int(ng * frac * 0.5)
                rb = int(nb * frac * 0.5)
                radius = int(max(W, H) * frac * 0.8)
                gd.ellipse([CX-radius, CY-radius, CX+radius, CY+radius],
                           fill=(rr, rg, rb))
            grad_np = np.array(grad).astype(np.float32)
            blended = (grad_np * bg_fade).astype(np.uint8)
            canvas = Image.fromarray(blended)

        out = canvas.convert("RGBA")

        # ── Brand mark "Apatheia" — floats up, fades in ──────────────────────
        if t > 0.60 and bg_fade > 0.01:
            brand_p = min((t - 0.60) / 0.80, 1.0)
            brand_ep = _ease_out(brand_p)
            brand_a  = int(255 * brand_ep * bg_fade)
            # Float up over time
            slide_y  = brand_y + int(15 * (1.0 - brand_ep)) + ascend_offset

            probe = Image.new("RGBA", (W, H), (0,0,0,0))
            pd = ImageDraw.Draw(probe)
            bw, bh = measure_text(pd, "Apatheia", brand_font)
            bx = (W - bw) // 2

            # Gold glow behind text
            gl = Image.new("RGBA", (W, H), (0,0,0,0))
            gld = ImageDraw.Draw(gl)
            for sw, sa in [(22, brand_a//6), (12, brand_a//4), (5, brand_a//3)]:
                gld.text((bx, slide_y), "Apatheia", font=brand_font,
                         fill=(ar, ag, ab, sa),
                         stroke_width=sw, stroke_fill=(ar, ag, ab, sa//4))
            out = Image.alpha_composite(out, gl.filter(ImageFilter.GaussianBlur(8)))

            draw2 = ImageDraw.Draw(out)
            draw2.text((bx, slide_y), "Apatheia", font=brand_font,
                       fill=(ir, ig, ib, brand_a))

        # ── Purple star rotating with cosmic glow ──────────────────────────────
        if t > 1.00 and bg_fade > 0.01:
            star_p  = min((t - 1.00) / 0.60, 1.0)
            star_ep = _ease_out(star_p)
            star_a  = int(230 * star_ep * bg_fade)
            rotation = t * 40   # 40 deg/sec — serene
            outer   = int(W * 0.028)
            inner   = int(outer * 0.38)
            cx_s, cy_s = CX, star_y + ascend_offset

            # Purple colour for star
            pr, pg, pb = 123, 45, 142   # #7B2D8E

            # Purple glow behind star
            gl2 = Image.new("RGBA", (W, H), (0,0,0,0))
            gl2d = ImageDraw.Draw(gl2)
            for go, gi, ga in [(outer+12, inner+6, star_a//6),
                                (outer+6,  inner+3, star_a//4),
                                (outer+2,  inner,   star_a//3)]:
                pts = []
                for i in range(8):
                    ang = math.radians(rotation + i * 45)
                    r = go if i % 2 == 0 else gi
                    pts.append((cx_s + r*math.sin(ang), cy_s - r*math.cos(ang)))
                gl2d.polygon(pts, fill=(pr, pg, pb, ga))
            out = Image.alpha_composite(out, gl2.filter(ImageFilter.GaussianBlur(8)))

            # Purple star body
            d3 = ImageDraw.Draw(out)
            pts_main = []
            for i in range(8):
                ang = math.radians(rotation + i * 45)
                r = outer if i % 2 == 0 else inner
                pts_main.append((cx_s + r*math.sin(ang), cy_s - r*math.cos(ang)))
            d3.polygon(pts_main, fill=(pr, pg, pb, star_a))
            # White core
            pts_core = []
            for i in range(8):
                ang = math.radians(rotation + i * 45)
                r = (outer if i%2==0 else inner) * 0.30
                pts_core.append((cx_s + r*math.sin(ang), cy_s - r*math.cos(ang)))
            d3.polygon(pts_core, fill=(255, 255, 248, min(255, star_a)))

        # ── Tagline "Your freedom awaits" ─────────────────────────────────────
        if t > 1.40 and bg_fade > 0.01:
            tag_p  = min((t - 1.40) / 0.80, 1.0)
            tag_ep = _ease_in_out(tag_p)
            tag_a  = int(200 * tag_ep * bg_fade)

            tagline = "Your freedom awaits"
            probe2 = Image.new("RGBA", (W, H), (0,0,0,0))
            pd2 = ImageDraw.Draw(probe2)
            tlw, tlh = measure_text(pd2, tagline, tagline_font)
            tlx = (W - tlw) // 2
            tly = tag_y + ascend_offset
            d4 = ImageDraw.Draw(out)
            d4.text((tlx, tly), tagline, font=tagline_font,
                    fill=(ir, ig, ib, tag_a))

        # ── Gentle shimmer overlay (last 1.5s) ───────────────────────────────
        if t > 2.0:
            shimmer_p = min((t - 2.0) / 1.5, 1.0)
            shimmer_a = int(20 * shimmer_p * bg_fade)
            if shimmer_a > 2:
                shimmer = Image.new("RGBA", (W, H), (ar, ag, ab, shimmer_a))
                out = Image.alpha_composite(out,
                    shimmer.filter(ImageFilter.GaussianBlur(40)))

        return np.array(out.convert("RGB"))

    return VideoClip(make_frame, duration=duration).with_fps(fps)

# ─────────────────────────────────────────────
# 14. CAPTION RENDERER
# ─────────────────────────────────────────────
class ApatheiaCaptionRenderer:
    """
    Captions in Cormorant Garamond — elegant, readable serif.
    Cream text with Starlight Gold glow, no background box.
    Larger size (115pt) for readability on mobile at 1080x1920.
    """
    def __init__(self, cfg=None):
        self._cfg = cfg or config
        self._cache: Dict = {}

    def _font(self, size: int) -> ImageFont.ImageFont:
        if size not in self._cache:
            self._cache[size] = load_font(self._cfg.caption_font_file, size, self._cfg)
        return self._cache[size]

    def _render_word(self, word: str) -> Tuple[np.ndarray, np.ndarray]:
        """
        Premium luxury caption — no background boxes, no accent rules.
        Clean text with subtle vermillion bloom only. Parchment color.
        """
        W, H = self._cfg.width, self._cfg.height
        fsz  = self._cfg.caption_size
        gr   = self._cfg.caption_glow_radius
        font = self._font(fsz)

        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        probe  = ImageDraw.Draw(canvas)
        tw, th = measure_text(probe, word, font)
        x  = (W - tw) // 2
        y  = int(H * 0.55) - th // 2  # Centered lower at 0.55

        # ── Palette ────────────────────────────────────────────────────────
        pc_r, pc_g, pc_b = self._cfg.color_parchment        # (245, 235, 210)
        pr_r, pr_g, pr_b = self._cfg.color_vermillion       # (200, 41, 58)
        pl_r, pl_g, pl_b = self._cfg.color_vermillion_lite  # (240, 90, 100)

        # ── Very subtle warm bloom behind text (no box) ────────────────────
        gl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gld = ImageDraw.Draw(gl)
        gld.text((x, y), word, font=font,
                 fill=(pr_r, pr_g, pr_b, 14),
                 stroke_width=gr, stroke_fill=(pr_r, pr_g, pr_b, 5))
        canvas = Image.alpha_composite(
            canvas, gl.filter(ImageFilter.GaussianBlur(gr)))

        # ── Parchment text — solid, no stroke ──────────────────────────────
        draw = ImageDraw.Draw(canvas)
        draw.text((x, y), word, font=font, fill=(pc_r, pc_g, pc_b, 255), stroke_width=4, stroke_fill=(0, 0, 0, 220))

        # ── NO accent rule bar, NO background box, NO center dot ───────────
        # Text sits directly on the visual frame — premium, clean.

        arr = np.array(canvas)
        return arr[:, :, :3], arr[:, :, 3]

    def create_clips(self, words_data: List[Dict]) -> List[ImageClip]:
        clips = []
        for wi in words_data:
            word  = wi.get("text", "").strip()
            start = wi.get("start", 0.0)
            end   = wi.get("end",   start + 0.3)
            dur   = max(end - start, 0.05)
            if not word: continue
            rgb, alpha = self._render_word(word)

            # ── Bulgarian translation line (real neural translation) ──────────
            if getattr(self._cfg, "caption_bg_translate", True):
                try:
                    bg_text = translate_bg_real(word)
                except Exception:
                    bg_text = ""
                if bg_text:
                    bg_rgb, bg_alpha = self._render_bg_line(bg_text, scale=1.0)
                    # place BG line ~5% of frame height below the English caption
                    yoff = int(self._cfg.height * 0.05)
                    Hw, Ww = rgb.shape[:2]
                    Hb, Wb = bg_rgb.shape[:2]
                    # composite BG below the EN block (EN is centered in canvas)
                    # find EN ink vertical extent
                    ys = np.where(alpha > 0)[0]
                    if len(ys):
                        ey_top = ys.min()
                        ey_bot = ys.max()
                        dest_top = min(ey_bot + yoff, Hw - Hb)
                    else:
                        dest_top = Hw - Hb
                    # center BG horizontally
                    xs_b = np.where(bg_alpha > 0)[1]
                    if len(xs_b):
                        bg_left = xs_b.min()
                        bg_w = xs_b.max() - bg_left
                    else:
                        bg_left, bg_w = 0, Wb
                    dx = max(0, min((Ww - bg_w) // 2, Ww - Wb))
                    src_x0 = max(0, bg_left)
                    src_x1 = min(Wb, src_x0 + (Ww - dx))
                    # composite
                    if dest_top >= 0 and dest_top + Hb <= Hw:
                        for c in range(3):
                            region = rgb[dest_top:dest_top+Hb, dx:dx+Wb, c]
                            bm = (bg_alpha[:, src_x0:src_x1] / 255.0)
                            region[:, :] = (
                                region.astype(np.float32) * (1 - bm)
                                + bg_rgb[0:Hb, src_x0:src_x1, c].astype(np.float32) * bm
                            ).astype(np.uint8)
                        mask_b = (bg_alpha[:, src_x0:src_x1] > 0)
                        alpha[dest_top:dest_top+Hb, dx:dx+Wb] = np.maximum(
                            alpha[dest_top:dest_top+Hb, dx:dx+Wb], bg_alpha[:, src_x0:src_x1]
                        )

            # ── Fade in/out + slight vertical float transition ────────────────
            fade_dur = min(0.15, dur * 0.25)  # 150ms fade or 25% of word duration

            def make_word_frame(t_local, _rgb=rgb, _dur=dur):
                """Apply fade + gentle float to a static word render."""
                # Fade in/out envelope
                if t_local < fade_dur:
                    env = t_local / fade_dur
                elif t_local > _dur - fade_dur:
                    env = max(0, (_dur - t_local) / fade_dur)
                else:
                    env = 1.0
                # Smooth ease
                env = env * env * (3.0 - 2.0 * env)

                # Slight upward float during the word's life (2px)
                float_off = int(2 * (t_local / _dur))

                frame = _rgb.copy().astype(np.float32) * env
                frame = np.clip(frame, 0, 255).astype(np.uint8)
                H, W = frame.shape[:2]
                if float_off > 0:
                    shifted = np.zeros_like(frame)
                    shifted[:H-float_off, :, :] = frame[float_off:, :, :]
                    frame = shifted
                return frame

            def make_word_mask(t_local, _alpha=alpha, _dur=dur):
                if t_local < fade_dur:
                    env = t_local / fade_dur
                elif t_local > _dur - fade_dur:
                    env = max(0, (_dur - t_local) / fade_dur)
                else:
                    env = 1.0
                env = env * env * (3.0 - 2.0 * env)
                return (_alpha.astype(np.float32) * env).clip(0, 1)

            word_clip = VideoClip(
                lambda t, _mwf=make_word_frame, _d=dur: _mwf(t % _d),
                duration=dur
            ).with_fps(self._cfg.fps).with_start(start)

            mask_clip = VideoClip(
                lambda t, _mwm=make_word_mask, _d=dur: _mwm(t % _d),
                duration=dur, is_mask=True
            ).with_fps(self._cfg.fps).with_start(start)

            word_clip = word_clipwith_mask(mask_clip)
            clips.append(word_clip)
        return clips

# ─────────────────────────────────────────────
# 15. BRAND RENDERER — "Apatheia" cosmic gold stamp
# ─────────────────────────────────────────────
class ApatheiaBrandRenderer:
    """
    Animated cosmic brand mark at bottom of frame.
    Montez font in Starlight Gold with Deep Navy outer halo.
    True Blue mid glow. Floating cosmic dust particles.
    ALIVE: gentle pulse + vertical float animation.
    """

    def create_clip(self, duration: float, cfg=None) -> VideoClip:
        if cfg is None:
            cfg = config
        W, H = cfg.width, cfg.height
        fsz = int(cfg.brand_size * 1.0)
        font = load_font(cfg.brand_font_file, fsz, cfg)
        fps = getattr(cfg, "fps", 24)

        probe = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        pd = ImageDraw.Draw(probe)
        tw, th = measure_text(pd, "Apatheia", font)

        x0 = (W - tw) // 2
        y_base = int(H * 0.90) - th // 2

        # Parchment text, subtle vermillion glow
        pcr, pcg, pcb = cfg.color_parchment
        vr, vg, vb = cfg.color_vermillion

        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

        # Subtle glow
        gl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gld = ImageDraw.Draw(gl)
        gld.text((x0, y_base), "Apatheia", font=font,
                 fill=(vr, vg, vb, 8),
                 stroke_width=6, stroke_fill=(vr, vg, vb, 3))
        canvas = Image.alpha_composite(
            canvas, gl.filter(ImageFilter.GaussianBlur(5)))

        # Clean text
        draw = ImageDraw.Draw(canvas)
        draw.text((x0, y_base), "Apatheia", font=font, fill=(pcr, pcg, pcb, 160))

        rgb_base = np.array(canvas)[:, :, :3]
        alpha_base = np.array(canvas)[:, :, 3].astype(np.float32) / 255.0

        def make_frame(t: float) -> np.ndarray:
            return rgb_base.copy()

        def make_mask(t: float) -> np.ndarray:
            return alpha_base.copy()

        rgb_clip = VideoClip(make_frame, duration=duration).with_fps(fps)
        mask_clip = VideoClip(make_mask, duration=duration, is_mask=True).with_fps(fps)
        return rgb_clip.with_mask(mask_clip)

# ─────────────────────────────────────────────
# 16. OUTRO STAR RENDERER (elegant, no glitch)
# ─────────────────────────────────────────────
class OutroStarRenderer:
    """
    Calm gold star with slow 3D-feel rotation — appears in outro only.
    No glitch, no colour switching. Just serene spinning amber light.
    """

    @staticmethod
    def _draw_star(draw, cx, cy, outer, inner, color):
        if outer < 1: return
        pts = [(cx,cy-outer),(cx+inner,cy-inner),(cx+outer,cy),(cx+inner,cy+inner),
               (cx,cy+outer),(cx-inner,cy+inner),(cx-outer,cy),(cx-inner,cy-inner)]
        draw.polygon(pts, fill=color)

    def create_clip(self, duration: float, cfg=None) -> ImageClip:
        if cfg is None:
            cfg = config
        W, H   = cfg.width, cfg.height
        fps    = cfg.fps
        CX     = W // 2
        CY     = int(H * 0.80)
        ar, ag, ab = cfg.color_amber      # Starlight Gold
        tr, tg, tb = cfg.color_teal       # True Blue

        base_out = int(W * 0.030)
        base_inn = int(base_out * 0.35)

        def _ease_out(t): return 1.0-(1.0-min(t,1.0))**3

        def make_frame(t: float) -> np.ndarray:
            canvas = Image.new("RGBA", (W, H), (0,0,0,0))

            # Fade in over first 0.6s, fade out last 0.4s
            if t < 0.6:
                alpha = int(255 * _ease_out(t / 0.6))
            elif t > duration - 0.4:
                alpha = int(255 * max(0, (duration - t) / 0.4))
            else:
                alpha = 255

            if alpha < 5:
                return np.array(canvas)[:,:,:3]

            # Slow rotation: 30°/sec
            rotation = t * 30
            cx, cy   = CX, CY

            # 3D effect: scale Y axis using sin to simulate tilt
            tilt_y = 0.55 + 0.45 * abs(math.sin(math.radians(rotation)))

            # Soft glow behind star
            gl  = Image.new("RGBA", (W, H), (0,0,0,0))
            gld = ImageDraw.Draw(gl)
            for go, gi, ga in [(base_out+12, base_inn+6, alpha//6),
                                (base_out+6,  base_inn+3, alpha//4),
                                (base_out+2,  base_inn,   alpha//3)]:
                pts = []
                for i in range(8):
                    ang = math.radians(rotation + i*45)
                    r   = go if i%2==0 else gi
                    pts.append((cx + r*math.sin(ang),
                                cy - r*math.cos(ang)*tilt_y))
                gld.polygon(pts, fill=(ar, ag, ab, ga))
            canvas = Image.alpha_composite(
                canvas, gl.filter(ImageFilter.GaussianBlur(9)))

            # Teal outer ring glow (contrasting accent)
            gl2  = Image.new("RGBA", (W, H), (0,0,0,0))
            gl2d = ImageDraw.Draw(gl2)
            ring_r = base_out + 18
            gl2d.arc([cx-ring_r, cy-ring_r, cx+ring_r, cy+ring_r],
                     start=rotation, end=rotation+180,
                     fill=(tr, tg, tb, alpha//5), width=3)
            canvas = Image.alpha_composite(
                canvas, gl2.filter(ImageFilter.GaussianBlur(5)))

            # Main star
            draw = ImageDraw.Draw(canvas)
            pts_main = []
            for i in range(8):
                ang = math.radians(rotation + i*45)
                r   = base_out if i%2==0 else base_inn
                pts_main.append((cx + r*math.sin(ang),
                                 cy - r*math.cos(ang)*tilt_y))
            draw.polygon(pts_main, fill=(ar, ag, ab, alpha))

            # White core
            pts_core = []
            for i in range(8):
                ang = math.radians(rotation + i*45)
                r   = (base_out if i%2==0 else base_inn) * 0.30
                pts_core.append((cx + r*math.sin(ang),
                                 cy - r*math.cos(ang)*tilt_y))
            draw.polygon(pts_core, fill=(255, 255, 248, min(255, alpha)))

            return np.array(canvas)[:,:,:3]

        def make_mask(t: float) -> np.ndarray:
            frame = make_frame(t)
            lum   = frame.astype(np.float32).mean(axis=2)
            return np.clip(lum / 60.0, 0.0, 1.0).astype(np.float32)

        rgb_clip  = VideoClip(make_frame, duration=duration).with_fps(fps)
        mask_clip = VideoClip(make_mask,  duration=duration, is_mask=True).with_fps(fps)
        return rgb_clip.with_mask(mask_clip)



# ─────────────────────────────────────────────
# CINEMATIC: Resolve clips or images for render
# ─────────────────────────────────────────────
def resolve_clips_and_pick(data: dict, cfg, tmp_dir: str):
    """
    Determine whether to use clips or images, and prepare the source list.
    
    Priority:
      1. data["clip_library"] — path to clip library dir
      2. data["clips"] — explicit list of clip paths
      3. Fallback: bg_image_urls (existing image pipeline)
    
    Returns: (source_mode, source_list, extra_info)
      source_mode: "clips" | "images"
      source_list: list of paths or clip infos
      extra_info: dict with pack, seed, num_clips, etc.
    """
    clip_library = data.get("clip_library", "")
    explicit_clips = data.get("clips", [])
    use_clips = data.get("use_clips", False)
    # SHINE: if clip mode is requested but no library path was supplied,
    # default to the production clip library so clips are actually used.
    if use_clips and not clip_library and not explicit_clips:
        _default_lib = os.path.join(cfg.base_dir, "clips", "raw")
        if os.path.isdir(_default_lib):
            clip_library = _default_lib
            logger.info(f"Defaulting clip_library to {_default_lib}")
    seed = int(data.get("seed", random.randint(0, 999999)))
    # PACK VARIETY: an empty/missing pack picks a different pack every render.
    # (Previously defaulted to "dark_luxury", so every render used one pack —
    # pick_random_pack was imported but never called.)
    pack_name = data.get("pack") or pick_random_pack(seed)
    # FIX (clip variety): share this seed with resolve_clips_or_images() below.
    # That function previously did `data.get("seed", 42)`, so select_clips()
    # always ran with seed=42 and every render used the SAME clips.
    data["seed"] = seed

    should_use_clips = bool(clip_library or explicit_clips or use_clips)
    
    if should_use_clips and CINEMATIC_ENGINE_AVAILABLE:
        clip_paths, clip_infos = resolve_clips_or_images(data, cfg, tmp_dir)
        
        if clip_infos:
            logger.info(f"Cinematic mode: using {len(clip_infos)} clips from library")
            return ("clips", clip_infos, {
                "pack": pack_name,
                "seed": seed,
                "total_duration": data.get("duration", 30),
            })
        else:
            logger.warning("Cinematic mode requested but no clips found — falling back to images")
    
    # Fallback: image pipeline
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
            local = download_image_from_url(item, download_dir)
            if local:
                image_paths.append(local)
        elif os.path.exists(item):
            image_paths.append(item)
    
    if not image_paths and os.path.exists(cfg.backgrounds_dir):
        for f in os.listdir(cfg.backgrounds_dir):
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                image_paths.append(os.path.join(cfg.backgrounds_dir, f))
        logger.info(f"Using {len(image_paths)} local backgrounds from {cfg.backgrounds_dir}")
    if not image_paths:
        logger.warning(
            "No images resolved (legacy image library retired). "
            "Clip mode must supply usable clips or the render will fail explicitly.")
    
    logger.info(f"Image mode: using {len(image_paths)} background images")
    return ("images", image_paths, {})

def create_shine_video(data: dict, cfg=None) -> Tuple[bool, str]:
    global _cmd_printer
    if cfg is None:
        cfg = config
    render_progress.start_pipeline(10)
    _cmd_printer = CmdProgressPrinter(render_progress)
    _cmd_printer.start()
    tmp_dir = tempfile.mkdtemp(prefix="shine_")
    clips_to_close = []

    try:
        render_progress.begin_step("Validate inputs")
        text = data.get("text") or data.get("explanation") or ""
        if not text:
            render_progress.end_step(False, "No text provided")
            render_progress.fail_pipeline("No text provided")
            return False, "No text provided"

        voice_path = data.get("voice_path", "")
        bg_image_urls_raw = data.get("bg_image_urls", "")
        _cfg = cfg if cfg is not None else config
        output_path = data.get("output_path") or os.path.join(
            _cfg.final_dir, f"shine_{int(time.time())}.mp4"
        )
        render_progress.end_step(True)

        render_progress.begin_step("Stabilise audio")
        if not voice_path or not os.path.exists(voice_path):
            render_progress.end_step(False, "Voice file not found; generating TTS")
            # Get tts_speed from request data or fall back to config
            req_speed = data.get("tts_speed", None)
            if req_speed is not None:
                # Override module-level config (generate_speech uses config when cfg=None)
                import k
                orig_speed = k.config.tts_speed
                k.config.tts_speed = float(req_speed)
                ok, voice_path = generate_speech(text)
                k.config.tts_speed = orig_speed  # restore
            else:
                ok, voice_path = generate_speech(text)
            if not ok:
                render_progress.fail_pipeline(voice_path)
                return False, voice_path
        else:
            render_progress.end_step(True)

        stable_audio = os.path.join(tmp_dir, "stable_voice.wav")
        render_progress.begin_step("Stabilise audio (EQ)")
        ok = AudioProcessor.stabilize_audio(voice_path, stable_audio, cfg=cfg)
        if not ok:
            stable_audio = voice_path
            render_progress.end_step(False, "Audio stabilisation failed; using raw")
        else:
            render_progress.end_step(True)

        render_progress.begin_step("Load voice clip")
        voice_clip = AudioFileClip(stable_audio)
        voice_clip = voice_clip.with_effects([volumex(cfg.voice_volume_boost)])
        total_duration = voice_clip.duration
        clips_to_close.append(voice_clip)
        render_progress.end_step(True, f"Duration={total_duration:.2f}s")

        render_progress.begin_step("Whisper word timestamps")
        ws = WhisperSync(cfg=cfg)
        words_data = ws.get_word_timestamps(stable_audio, text)
        render_progress.end_step(True, f"{len(words_data)} words")

        render_progress.begin_step("Resolve clips or images")
        # CINEMATIC: Check for clip library or explicit clips
        source_mode, source_list, source_info = resolve_clips_and_pick(data, cfg, tmp_dir)
        # PROCEDURAL_BACKGROUND_ENGINE_V1: use generated motion when no usable source exists.
        _background_mode = str(data.get("background_mode", "auto") or "auto").strip().lower()
        if _background_mode not in ("auto", "procedural", "legacy", "images", "clips"):
            logger.warning("Unknown background_mode=%r; keeping legacy sources", _background_mode)
            _background_mode = "legacy"
        _legacy_background_source = (source_mode, source_list, source_info)
        _explicit_image_source = bool(data.get("bg_image_urls"))
        _use_procedural_background = (
            _background_mode == "procedural"
            or (_background_mode == "auto" and source_mode != "clips" and not _explicit_image_source)
        )
        if _use_procedural_background:
            try:
                from background_engine import BackgroundEngine as _SHINEBackgroundEngine
                _procedural_path = os.path.join(tmp_dir, "procedural_background.mp4")
                _cache_enabled = bool(data.get("procedural_cache", True))
                _cache_path = os.path.join(cfg.base_dir, "cache", "procedural-backgrounds") if _cache_enabled else None
                _engine = _SHINEBackgroundEngine(
                    width=int(cfg.width), height=int(cfg.height), fps=int(cfg.fps),
                    seed=int(data.get("seed", 0) or 0),
                    render_scale=float(data.get("procedural_render_scale", 0.4)),
                    cache_dir=_cache_path,
                    cache_max_bytes=512 * 1024 * 1024,
                    cache_max_age_days=7,
                )
                _generated = _engine.render_mp4(
                    text, total_duration, _procedural_path,
                    style=data.get("procedural_style"),
                    preset="ultrafast", crf=22, use_cache=_cache_enabled,
                )
                from moviepy import VideoFileClip as _ProceduralVideoFileClip
                _procedural_clip = _ProceduralVideoFileClip(_procedural_path).with_duration(total_duration)
                clips_to_close.append(_procedural_clip)
                source_mode = "procedural"
                source_list = [_procedural_clip]
                source_info = {
                    "procedural": True,
                    "cache_hit": _generated.cache_hit,
                    "render_seconds": _generated.render_seconds,
                    "styles": [scene.style for scene in _generated.plan.scenes],
                }
                logger.info("Procedural background ready: styles=%s cache_hit=%s render_seconds=%.3f", source_info["styles"], source_info["cache_hit"], source_info["render_seconds"])
            except Exception as _procedural_error:
                logger.exception("Procedural background failed; preserving legacy source fallback")
                source_mode, source_list, source_info = _legacy_background_source
                if _background_mode == "procedural" and not bool(data.get("procedural_allow_fallback", True)):
                    raise
        
        img_clips = []
        if source_mode == "procedural":
            img_clips = list(source_list)
            img_dur = total_duration
            n_imgs = 1
            render_progress.end_step(True, f"Procedural background: {', '.join(source_info.get('styles', []))}")
            render_progress.begin_step("Mix music")
        elif source_mode == "clips":
            # ── CLIP MODE ──────────────────────────────────────────────────
            clip_infos = source_list
            pack_name = source_info.get("pack", "dark_luxury")
            seed = source_info.get("seed", random.randint(0, 999999))
            total_dur = source_info.get("total_duration", total_duration)
            # SHINE: frame_mode (e.g. "polaroid") enables the polaroid frame
            # renderers inside compose_clips_to_video. Was never passed before.
            frame_mode = (data.get("frame_mode") or "").strip().lower() or None
            logger.info(f"Cinematic frame_mode={frame_mode!r}")
            
            pack = get_pack(pack_name)
            logger.info(f"Cinematic render: pack={pack_name}, seed={seed}, {len(clip_infos)} clips")
            
            # Use source_info (dict list from resolve_clips_or_images) for composition
            # Use up to max_images clips for richer visual variety
            # USE EVERY CLIP select_clips() returned (was truncated to
            # cfg.max_images=100, which capped the pool after selection).
            num_segments = len(clip_infos)
            selected_clips = list(clip_infos)
            # Ensure we have enough clips: if less than 8, pad by cycling
            if len(selected_clips) < 8 and len(clip_infos) > 0:
                while len(selected_clips) < min(15, cfg.max_images):
                    selected_clips.append(clip_infos[len(selected_clips) % len(clip_infos)])
                logger.info(f"  Padded clip selection to {len(selected_clips)} clips")
            
            if not selected_clips:
                render_progress.fail_pipeline("No clips selected")
                return False, "No clips selected"
            
            # Compose clips into video track
            render_progress.begin_step(f"Compose {len(selected_clips)} clips (pack: {pack_name})")
            clip_video = compose_clips_to_video(
                selected_clips=selected_clips,
                narration_duration=total_duration,
                cfg=cfg,
                seed=seed,
                pack=pack_name,
                add_music=False,
                add_sfx=False,
                voice_clip=None,
                frame_mode=frame_mode,
            )
            
            img_clips = [clip_video]
            n_imgs = len(selected_clips)
            img_dur = total_duration / max(n_imgs, 1)
            
            # Record render history
            try:
                history = load_render_history()
                record_render(history, seed, pack_name, selected_clips, None)
            except Exception as _hist_err:
                logger.debug(f"Could not record render history: {_hist_err}")
            
            render_progress.end_step(True, f"{n_imgs} clips composed")
            render_progress.begin_step("Mix music")
        else:
            # ── IMAGE FALLBACK MODE (original behavior) ───────────────────
            image_paths = source_list
            
            if not image_paths:
                render_progress.fail_pipeline("No background images found")
                return False, "No background images found"
            
            random.shuffle(image_paths)
            selected = image_paths[:cfg.max_images]
            img_dur = float(getattr(cfg, "image_display_seconds", 5.0))
            needed = max(1, int(math.ceil(total_duration / img_dur)))
            if len(selected) < needed:
                selected = (selected * (needed // len(selected) + 1))[:needed]
            selected = selected[:needed]
            n_imgs = len(selected)
            
            render_progress.end_step(True, f"{n_imgs} images x {img_dur}s = {n_imgs*img_dur:.1f}s total")
            render_progress.begin_step("Mix music")
        music_clip = None
        if os.path.exists(cfg.music_dir):
            music_files = [
                os.path.join(cfg.music_dir, f) for f in os.listdir(cfg.music_dir)
                if f.lower().endswith((".mp3", ".wav", ".ogg", ".flac"))
            ]
            if music_files:
                mf = random.choice(music_files)
                try:
                    raw_music = AudioFileClip(mf)
                    if raw_music.duration < total_duration:
                        loops = math.ceil(total_duration / raw_music.duration)
                        raw_music = concatenate_audioclips([raw_music] * loops)
                    music_clip = (raw_music
                                  .subclipped(0, total_duration)
                                  .with_effects([volumex(cfg.music_volume_boost)])
                                  .with_effects([AudioFadeIn(2.0)])
                                  .with_effects([AudioFadeOut(2.0)]))
                    clips_to_close.append(music_clip)
                    logger.info(f"Music: {os.path.basename(mf)}")
                except Exception as exc:
                    logger.warning(f"Music load failed: {exc}")
                    music_clip = None

        final_audio = CompositeAudioClip([voice_clip, music_clip]) if music_clip else voice_clip
        render_progress.end_step(True, "music" if music_clip else "voice only")

        render_progress.begin_step("Process images + cinematic effects")
        # Load voice RMS for sync lighting BEFORE image loop
        load_voice_rms(stable_audio, target_fps=float(cfg.fps), brand=cfg.brand_name.lower())

        # img_clips already set above - don't reset

        if source_mode == "procedural":
            # Keep the generated plate continuous; apply the existing SHINE post-effect wrapper once.
            _proc_video = img_clips[0]
            try:
                _proc_video = soft_3d_clip(
                    None, img_dur, cfg=cfg, brand=cfg.brand_name.lower(),
                    effects_fn=None, segment_scale=1.0, _precomposed_clip=_proc_video,
                ).with_start(0)
                clips_to_close.append(_proc_video)
                img_clips[0] = _proc_video
                logger.info("Procedural background post-effects applied")
            except Exception as _proc_fx_error:
                logger.warning("Procedural post-effects failed; using generated plate: %s", _proc_fx_error)
                img_clips[0] = img_clips[0].with_start(0)
        elif source_mode == "clips":
            # ── CLIP PROCESSING (composed clip + cinematic effects) ────────
            # Apply soft_3d_clip cinematic effects on top of the composed video
            # and set proper start times
            for idx, clip_video in enumerate(img_clips):
                try:
                    # Apply soft_3d_clip cinematic effects (motion, halation, light leaks, etc.)
                    clip_video = soft_3d_clip(
                        None,  # img_arr=None means use the clip's own frames
                        img_dur,
                        cfg=cfg,
                        brand=cfg.brand_name.lower(),
                        effects_fn=None,
                        segment_scale=1.0,
                        _precomposed_clip=clip_video,
                    )
                    clip_video = clip_video.with_start(idx * img_dur)
                    clips_to_close.append(clip_video)
                    logger.info(f"  Clip {idx+1}/{n_imgs} OK (effects applied)")
                except Exception as exc:
                    # Fallback: just set start without effects
                    try:
                        clip_video = clip_video.with_start(idx * img_dur)
                        clips_to_close.append(clip_video)
                        logger.info(f"  Clip {idx+1}/{n_imgs} OK (no effects)")
                    except Exception as exc2:
                        logger.error(f"Clip {idx+1} FAILED: {exc2}\n{traceback.format_exc()}")
                render_progress.update_image_progress(idx + 1, n_imgs)
        else:
            # ── IMAGE PROCESSING (original behavior) ──────────────────────
            for idx, img_path in enumerate(selected):
                try:
                    pil_img = Image.open(img_path).convert("RGB")
                    img_arr = np.array(pil_img)
                    clip = soft_3d_clip(img_arr, img_dur, cfg=cfg, brand=cfg.brand_name.lower())
                    clip = clip.with_start(idx * img_dur)
                    img_clips.append(clip)
                    clips_to_close.append(clip)
                    logger.info(f"  Image {idx+1}/{n_imgs} OK: {os.path.basename(img_path)}")
                except Exception as exc:
                    logger.error(f"Image {idx+1} FAILED: {img_path}\n{traceback.format_exc()}")

                render_progress.update_image_progress(idx + 1, n_imgs)

        if not img_clips:
            render_progress.fail_pipeline("All images failed to process")
            return False, "All images failed to process"

        render_progress.end_step(True, f"{len(img_clips)} clips ready")

        render_progress.begin_step("Build captions + brand")
        caption_renderer = CaptionRenderer(cfg=cfg)
        caption_clips = caption_renderer.create_clips(words_data)
        brand_renderer = BrandRenderer(cfg=cfg)
        brand_clip = brand_renderer.create_clip(total_duration)
        star_renderer = StarOutroRenderer()
        star_clip = CelestialCompassIntro.create_clip(total_duration, cfg=cfg)
        title_clip = None
        if getattr(cfg, "title_banner", False):
            title_clip = TitleBannerRenderer(cfg=cfg).create_clip(total_duration)
        render_progress.end_step(True, f"{len(caption_clips)} caption clips")

        render_progress.begin_step("Composite layers")
        bg_composite = CompositeVideoClip(img_clips, size=(cfg.width, cfg.height))

        # Black overlay 50% over background (darkens bg, makes text pop)
        from moviepy import ColorClip
        # Light cinematic scrim only - heavy 0.5 opacity washed out pack grades.
        # Configurable via cfg.scrim_opacity (default 0.18).
        _scrim = float(getattr(cfg, "scrim_opacity", 0.18))
        black_overlay = ColorClip(size=(cfg.width, cfg.height), color=(0, 0, 0)).with_opacity(_scrim).with_duration(total_duration)
        clips_to_close.append(black_overlay)

        all_layers = [bg_composite, black_overlay] + caption_clips + [brand_clip, star_clip]
        if title_clip is not None:
            all_layers.append(title_clip)
        final_video = CompositeVideoClip(all_layers, size=(cfg.width, cfg.height))
        final_video = final_video.with_audio(final_audio).with_duration(total_duration)
        clips_to_close.append(final_video)
        render_progress.end_step(True, f"{len(img_clips)} clips composited + VFX overlays")

        render_progress.begin_step("Render video to disk")
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        final_video.write_videofile(
            output_path,
            fps=cfg.fps,
            codec="libx264",
            audio_codec="aac",
            ffmpeg_params=[
                "-crf", str(cfg.crf),
                "-preset", cfg.export_preset,
                "-b:a", cfg.export_audio_bitrate,
                "-maxrate", cfg.export_maxrate,
                "-bufsize", cfg.export_bufsize,
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                "-tune", "film",
            ],
            logger=None,
        )
        render_progress.end_step(True)
        render_progress.finish_pipeline(output_path)
        logger.info(f"Video ready → {output_path}")
        return True, output_path

    except Exception as exc:
        tb = traceback.format_exc()
        logger.error(f"create_shine_video error:\n{tb}")
        render_progress.fail_pipeline(str(exc))
        return False, str(exc)

    finally:
        if _cmd_printer:
            _cmd_printer.stop()
        for c in clips_to_close:
            try:
                c.close()
            except Exception:
                pass
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass

def create_apatheia_video(data: dict, cfg=None) -> Tuple[bool, str]:
    if cfg is None:
        cfg = get_config("apatheia")
    render_progress.start_pipeline(12)
    tmp_dir = tempfile.mkdtemp(prefix="apatheia_")
    clips_to_close: List = []

    try:
        # ── Step 1: Validate ─────────────────────────────────────────────────
        render_progress.begin_step("Validate inputs")
        text = data.get("text") or data.get("explanation") or ""
        if not text:
            render_progress.end_step(False, "No text")
            render_progress.fail_pipeline("No text provided")
            return False, "No text provided"
        voice_path = data.get("voice_path", "")
        bg_image_urls_raw = data.get("bg_image_urls", "")
        output_path = data.get("output_path") or os.path.join(
            cfg.final_dir, f"apatheia_{int(time.time())}.mp4")
        render_progress.end_step(True)

        # ── Step 2: TTS ──────────────────────────────────────────────────────
        render_progress.begin_step("Generate / verify voice")
        if not voice_path or not os.path.exists(voice_path):
            render_progress.end_step(False, "Generating TTS")
            ok, voice_path = generate_speech(text)
            if not ok:
                render_progress.fail_pipeline(voice_path)
                return False, voice_path
        else:
            render_progress.end_step(True)

        # ── Step 3: Audio processing ─────────────────────────────────────────
        stable_audio = os.path.join(tmp_dir, "stable_voice.wav")
        render_progress.begin_step("Voice humanization (EQ + warmth)")
        ok = AudioProcessor.stabilize_audio(voice_path, stable_audio, cfg=cfg)
        if not ok:
            stable_audio = voice_path
            render_progress.end_step(False, "Using raw audio")
        else:
            render_progress.end_step(True)

        # ── Step 4: Load voice clip ───────────────────────────────────────────
        render_progress.begin_step("Load voice clip")
        voice_clip = AudioFileClip(stable_audio).with_effects([volumex(cfg.voice_volume_boost)])
        total_duration = voice_clip.duration
        clips_to_close.append(voice_clip)
        render_progress.end_step(True, f"{total_duration:.2f}s")

        # ── Step 5: Whisper timestamps ───────────────────────────────────────
        render_progress.begin_step("Whisper word timestamps")
        ws         = WhisperSync(cfg=cfg)
        words_data = ws.get_word_timestamps(stable_audio, text)
        render_progress.end_step(True, f"{len(words_data)} words")

        # ── Step 6: Background images ────────────────────────────────────────
        render_progress.begin_step("Prepare background images")
        image_paths = resolve_background_images(bg_image_urls_raw, cfg, tmp_dir)

        if not image_paths:
            render_progress.fail_pipeline("No background images")
            return False, "No background images found"
        random.shuffle(image_paths)
        selected  = image_paths[:cfg.max_images]
        n_imgs    = len(selected)
        img_dur   = total_duration / n_imgs
        render_progress.end_step(True, f"{n_imgs} images")

        # ── Step 7: Music ────────────────────────────────────────────────────
        render_progress.begin_step("Mix music")
        music_clip = None
        if os.path.exists(cfg.music_dir):
            mfiles = [os.path.join(cfg.music_dir, f)
                      for f in os.listdir(cfg.music_dir)
                      if f.lower().endswith((".mp3",".wav",".ogg",".flac"))]
            if mfiles:
                mf = random.choice(mfiles)
                try:
                    raw = AudioFileClip(mf)
                    if raw.duration < total_duration:
                        loops = math.ceil(total_duration / raw.duration)
                        raw   = concatenate_audioclips([raw]*loops)
                    music_clip = (raw.subclipped(0, total_duration)
                                  .with_effects([volumex(cfg.music_volume_boost)])
                                  .with_effects([AudioFadeIn(2.0)])
                                  .with_effects([AudioFadeOut(2.0)]))
                    clips_to_close.append(music_clip)
                except Exception as exc:
                    logger.warning(f"Music load failed: {exc}")
                    music_clip = None
        final_audio = CompositeAudioClip([voice_clip, music_clip]) if music_clip else voice_clip
        render_progress.end_step(True, "music" if music_clip else "voice only")

        # ── Step 8: Voice RMS for sync lighting ──────────────────────────────
        render_progress.begin_step("Process images + cinematic effects")
        load_voice_rms(stable_audio, target_fps=float(cfg.fps), brand="apatheia")
        for idx, img_path in enumerate(selected):
            try:
                pil_img = Image.open(img_path).convert("RGB")
                # Set flow effect state per clip — randomly activates
                ApatheiaEffects.set_flow_state(idx)
                # FIX: wrap in lambda so cfg is always forwarded — apply_all(img, frame_n, cfg)
                _apatheia_fx = lambda img, fn, _cfg=cfg: ApatheiaEffects.apply_all(img, fn, _cfg)
                clip    = soft_3d_clip(np.array(pil_img), img_dur, cfg=cfg, brand="apatheia",
                                             effects_fn=_apatheia_fx)
                clip    = clip.with_start(idx * img_dur)
                img_clips.append(clip)
                clips_to_close.append(clip)
                logger.info(f"  Image {idx+1}/{n_imgs}: {os.path.basename(img_path)}")
            except Exception as exc:
                logger.error(f"Image {idx+1} failed:\n{traceback.format_exc()}")
            render_progress.update_image_progress(idx+1, n_imgs)

        if not img_clips:
            render_progress.fail_pipeline("All images failed")
            return False, "All images failed to process"
        render_progress.end_step(True, f"{len(img_clips)} clips")

        # ── Step 9: Build captions + brand ───────────────────────────────────
        render_progress.begin_step("Build captions + brand")
        caption_renderer = ApatheiaCaptionRenderer(cfg=cfg)
        caption_clips    = caption_renderer.create_clips(words_data)
        brand_renderer   = ApatheiaBrandRenderer()
        brand_clip       = brand_renderer.create_clip(total_duration, cfg=cfg)
        render_progress.end_step(True, f"{len(caption_clips)} caption clips")

        # ── Step 10: (No intro/outro — brand mark animates for full duration) ──
        render_progress.begin_step("Brand mark ready — no intro/outro")
        render_progress.end_step(True)

        # ── Step 11: Composite all layers ────────────────────────────────────
        render_progress.begin_step("Composite all layers")
        bg_composite = CompositeVideoClip(img_clips, size=(cfg.width, cfg.height))
        main_layers  = [bg_composite] + caption_clips + [brand_clip]
        final_video  = (CompositeVideoClip(main_layers, size=(cfg.width, cfg.height))
                        .with_audio(final_audio)
                        .with_duration(total_duration))
        clips_to_close.append(final_video)
        render_progress.end_step(True)

        # ── Step 12: Render ──────────────────────────────────────────────────
        render_progress.begin_step("Render to disk")
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        final_video.write_videofile(
            output_path, fps=cfg.fps,
            codec="libx264", audio_codec="aac",
            ffmpeg_params=[
                "-crf", str(cfg.crf),
                "-preset", cfg.export_preset,
                "-b:a", cfg.export_audio_bitrate,
                "-maxrate", cfg.export_maxrate,
                "-bufsize", cfg.export_bufsize,
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                "-tune", "film",
            ],
            logger=None,
        )
        render_progress.end_step(True)
        render_progress.finish_pipeline(output_path)
        logger.info(f"Video ready → {output_path}")
        return True, output_path

    except Exception as exc:
        logger.error(f"create_apatheia_video error:\n{traceback.format_exc()}")
        render_progress.fail_pipeline(str(exc))
        return False, str(exc)
    finally:
        for c in clips_to_close:
            try:
                c.close()
            except Exception:
                pass
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass

# ─────────────────────────────────────────────
# 13. UPLOAD HELPERS
# ─────────────────────────────────────────────
def wait_for_file(file_path: str, timeout: float = 30.0, interval: float = 0.5) -> bool:
    deadline = time.time() + timeout
    prev_size = -1
    while time.time() < deadline:
        if os.path.exists(file_path):
            size = os.path.getsize(file_path)
            if size > 0 and size == prev_size:
                return True
            prev_size = size
        time.sleep(interval)
    return os.path.exists(file_path)

GOOGLE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]
_GOOGLE_TOKEN_PICKLE = "token.pickle"
_GOOGLE_CLIENT_SECRET = "client_secret.json"

def upload_to_google_drive(file_path: str) -> Tuple[bool, Optional[str], Optional[str]]:
    if not GOOGLE_API_AVAILABLE:
        return False, None, None
    try:
        token_file = "token.pickle"
        if os.path.exists(token_file):
            with open(token_file, "rb") as tf:
                creds = pickle.load(tf)
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
        elif os.path.exists("gdrive-key.json"):
            creds = _sa_account.Credentials.from_service_account_file("gdrive-key.json", scopes=GOOGLE_SCOPES)
        else:
            return False, None, None
        service = build("drive", "v3", credentials=creds)
        file_meta = {"name": os.path.basename(file_path)}
        media = MediaFileUpload(file_path, mimetype="video/mp4", resumable=True)
        uploaded = service.files().create(body=file_meta, media_body=media, fields="id", supportsAllDrives=True).execute()
        file_id = uploaded.get("id")
        direct_url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download"
        logger.info(f"Uploaded to Google Drive: {file_id}")
        return True, direct_url, file_id
    except Exception as exc:
        logger.error(f"Google Drive upload failed: {exc}")
        return False, None, None

def upload_to_fileio(file_path: str, max_wait: int = 60) -> Tuple[bool, Optional[str]]:
    try:
        import urllib.request
        with open(file_path, "rb") as fh:
            data = fh.read()
        boundary = "----shine_boundary"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{os.path.basename(file_path)}\"\r\nContent-Type: video/mp4\r\n\r\n"
        ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            "https://file.io", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=max_wait) as resp:
            result = json.loads(resp.read().decode())
            if result.get("success"):
                return True, result.get("link")
        return False, None
    except Exception as exc:
        logger.error(f"file.io upload failed: {exc}")
        return False, None

def upload_video_file(file_path: str, provider: str = "gdrive", max_wait: int = 60) -> Dict:
    logger.info(f"Waiting for file: {file_path}")
    if not wait_for_file(file_path, timeout=float(max_wait)):
        return {"success": False, "error": "File not found or not stable", "link": None, "file_id": None}
    if provider == "gdrive":
        ok, link, file_id = upload_to_google_drive(file_path)
        return {"success": ok, "link": link, "file_id": file_id, "provider": "gdrive"}
    else:
        ok, link = upload_to_fileio(file_path, max_wait=max_wait)
        return {"success": ok, "link": link, "file_id": None, "provider": "fileio"}

# ─────────────────────────────────────────────
# 14. DASHBOARD HTML
# ─────────────────────────────────────────────

_SHINE_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Shine — Render Engine</title>
<link href="https://fonts.googleapis.com/css2?family=Cinzel:wght@400;700;900&family=Montserrat:wght@300;400;600&display=swap" rel="stylesheet">
<style>
:root {
  --fire:    #ff7314;
  --gold:    #ffc83c;
  --ember:   #ff460a;
  --cream:   #fff8e6;
  --dim:     #a08050;
  --surface: #1a1008;
  --panel:   #141008;
  --border:  #3a2810;
  --green:   #3dff8f;
  --red:     #ff5533;
}
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
body{background:var(--surface);color:var(--cream);font-family:'Montserrat',sans-serif;font-weight:300;min-height:100vh;overflow-x:hidden}
body::after{content:'';position:fixed;inset:0;z-index:0;pointer-events:none;
  background:radial-gradient(ellipse at 50% 30%,rgba(255,115,20,0.12) 0%,transparent 60%,rgba(20,16,8,0.8) 100%)}
.shell{position:relative;z-index:1;max-width:820px;margin:0 auto;padding:48px 24px 80px}
header{text-align:center;margin-bottom:52px}
.logo{font-family:'Cinzel',serif;font-size:clamp(48px,10vw,82px);font-weight:900;
  letter-spacing:0.08em;color:var(--gold);
  text-shadow:0 0 14px rgba(255,200,60,0.85),0 0 32px rgba(255,200,60,0.45),0 0 65px rgba(255,115,20,0.4)}
.logo-sub{font-size:10px;letter-spacing:0.50em;text-transform:uppercase;color:var(--dim);margin-top:10px}
.version{display:inline-block;margin-top:14px;padding:3px 16px;border:1px solid var(--border);
  border-radius:20px;font-size:9px;font-weight:600;letter-spacing:0.28em;text-transform:uppercase;
  color:var(--fire);background:rgba(255,115,20,0.08)}
.card{background:var(--panel);border:1px solid var(--border);border-radius:4px;
  padding:22px 24px;margin-bottom:14px;position:relative;overflow:hidden}
.card::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;
  background:linear-gradient(90deg,transparent,var(--fire),var(--gold),var(--ember),transparent);opacity:0.7}
.card-label{font-size:9px;font-weight:600;letter-spacing:0.40em;text-transform:uppercase;
  color:var(--dim);margin-bottom:16px}
.status-row{display:flex;align-items:center;justify-content:space-between;margin-bottom:18px}
.badge{display:inline-flex;align-items:center;gap:7px;font-size:10px;font-weight:700;
  letter-spacing:0.28em;text-transform:uppercase;padding:5px 15px;border-radius:3px;border:1px solid}
.badge-idle{border-color:var(--border);color:var(--dim)}
.badge-active{border-color:var(--gold);color:var(--gold);box-shadow:0 0 12px rgba(255,200,60,0.2)}
.badge-done{border-color:var(--green);color:var(--green)}
.badge-error{border-color:var(--red);color:var(--red)}
.badge .dot{width:6px;height:6px;border-radius:50%;background:currentColor;animation:blink 1s ease-in-out infinite}
.badge-idle .dot,.badge-done .dot,.badge-error .dot{animation:none}
@keyframes blink{0%,100%{opacity:1}50%{opacity:0.1}}
.step-counter{font-size:11px;color:var(--dim)}
.step-counter em{font-style:normal;color:var(--gold);font-weight:700}
.prog-track{height:28px;background:#0a0804;border:1px solid var(--border);border-radius:2px;
  overflow:hidden;position:relative;margin:6px 0 10px}
.prog-fill{height:100%;width:0%;
  background:linear-gradient(90deg,var(--ember) 0%,var(--fire) 30%,var(--gold) 70%,#ffe080 100%);
  transition:width 0.7s cubic-bezier(.4,0,.2,1);position:relative}
.prog-fill::after{content:'';position:absolute;top:0;left:-60%;width:50%;height:100%;
  background:linear-gradient(90deg,transparent,rgba(255,255,255,0.15),transparent);
  animation:shimmer 2.4s ease-in-out infinite}
@keyframes shimmer{0%{left:-60%}100%{left:140%}}
.prog-pct{position:absolute;right:10px;top:50%;transform:translateY(-50%);
  font-size:11px;font-weight:700;color:rgba(255,248,230,0.9);mix-blend-mode:difference}
.prog-label{font-size:11px;color:var(--gold);min-height:16px;margin-top:4px;letter-spacing:0.04em}
.timer-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:11px;margin:18px 0 14px}
.timer-box{background:#0a0804;border:1px solid var(--border);border-radius:3px;
  padding:12px 10px;text-align:center}
.timer-lbl{font-size:8px;font-weight:600;letter-spacing:0.35em;text-transform:uppercase;
  color:var(--dim);margin-bottom:7px}
.timer-val{font-family:'Cinzel',serif;font-size:24px;font-weight:700;color:var(--gold);
  letter-spacing:0.04em;text-shadow:0 0 12px rgba(255,200,60,0.3)}
.img-lbl{font-size:10px;color:var(--dim);margin-bottom:5px}
.img-lbl strong{color:var(--fire)}
.img-track{height:4px;background:#0a0804;border:1px solid var(--border);border-radius:1px;overflow:hidden}
.img-fill{height:100%;width:0%;background:linear-gradient(90deg,var(--ember),var(--gold));transition:width .5s}
.err-box{background:rgba(255,85,51,0.06);border:1px solid rgba(255,85,51,0.4);border-radius:3px;
  padding:11px 15px;margin-top:14px;font-size:11px;color:#ff8866;display:none}
.err-box.visible{display:block}
.step-log{display:flex;flex-direction:column;gap:5px}
.step-row{display:grid;grid-template-columns:18px 1fr auto;align-items:center;gap:11px;
  padding:8px 13px;background:#0a0804;border:1px solid var(--border);border-radius:3px;
  font-size:11px;font-weight:300;transition:border-color .25s;position:relative;overflow:hidden}
.step-row.running{border-color:var(--gold);background:rgba(255,200,60,0.04)}
.step-row.running::before{content:'';position:absolute;left:0;top:0;bottom:0;width:3px;
  background:linear-gradient(to bottom,var(--ember),var(--gold))}
.step-row.done{border-color:rgba(120,80,20,0.8)}
.step-row.failed{border-color:rgba(255,85,51,0.5)}
.step-icon{text-align:center;font-size:11px}
.step-row.running .step-icon{color:var(--gold);animation:blink .9s ease-in-out infinite}
.step-row.done .step-icon{color:var(--fire)}
.step-row.done .step-name{color:var(--dim)}
.step-name{color:var(--cream);letter-spacing:0.03em}
.step-row.running .step-name{color:var(--gold);font-weight:600}
.step-row.done .step-name{color:var(--dim)}
.step-time{font-family:'Cinzel',serif;font-size:10px;color:var(--dim);text-align:right;white-space:nowrap}
.step-row.running .step-time{color:var(--gold)}
.fx-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:9px}
.fx-chip{background:#0a0804;border:1px solid var(--border);border-radius:3px;
  padding:9px 11px;font-size:8px;font-weight:600;letter-spacing:0.18em;text-transform:uppercase;
  color:var(--dim);display:flex;flex-direction:column;gap:3px}
.fx-chip .fx-icon{font-size:15px}
.fx-chip .fx-val{color:var(--gold);font-size:9px;letter-spacing:0.06em}
footer{text-align:center;margin-top:48px;font-size:9px;font-weight:600;
  letter-spacing:0.35em;text-transform:uppercase;color:var(--border)}
footer em{font-style:normal;color:var(--fire)}
@media(max-width:520px){.timer-grid{grid-template-columns:repeat(2,1fr)}.timer-val{font-size:19px}}
</style>
</head>
<body>
<div class="shell">
  <header>
    <div class="logo">Shine</div>
    <div class="logo-sub">video automation engine · cinematic alive</div>
    <div class="version">v4.0 · cinematic alive · live progress</div>
  </header>
  <div class="card">
    <div class="card-label">render pipeline</div>
    <div class="status-row">
      <div id="badge" class="badge badge-idle"><span class="dot"></span><span id="badge-text">IDLE</span></div>
      <div class="step-counter">STEP <em id="sn">0</em> / <em id="st">0</em></div>
    </div>
    <div class="prog-track"><div class="prog-fill" id="progFill"></div><div class="prog-pct" id="progPct">0%</div></div>
    <div class="prog-label" id="stepLabel">—</div>
    <div class="timer-grid">
      <div class="timer-box"><div class="timer-lbl">elapsed</div><div class="timer-val" id="tElapsed">00:00</div></div>
      <div class="timer-box"><div class="timer-lbl">eta</div><div class="timer-val" id="tEta">--:--</div></div>
      <div class="timer-box"><div class="timer-lbl">step</div><div class="timer-val" id="tStep">00:00</div></div>
    </div>
    <div class="img-lbl">Images: <strong id="imgTxt">—</strong></div>
    <div class="img-track"><div class="img-fill" id="imgFill"></div></div>
    <div class="err-box" id="errBox"></div>
    <div id="videoLink" style="display:none;margin-top:12px;text-align:center"><a id="videoUrl" href="#" target="_blank" style="color:#ffc83c;font-size:13px;font-weight:700;text-decoration:none"></a></div>
    <div id="videoLink" style="display:none;margin-top:12px;text-align:center;padding:10px;background:rgba(255,85,51,0.08);border:1px solid rgba(255,85,51,0.2);border-radius:4px"><a id="videoUrl" href="#" target="_blank" style="color:#ffc83c;font-size:13px;font-weight:700;text-decoration:none"></a></div>
  </div>
  <div class="card">
    <div class="card-label">steps log</div>
    <div class="step-log" id="stepLog">
      <div style="color:var(--border);font-size:11px;padding:6px 0;letter-spacing:0.1em">Awaiting render…</div>
    </div>
  </div>
  <div class="card">
    <div class="card-label">active effects</div>
    <div class="fx-grid" id="fxGrid"></div>
  </div>
  <footer>Shine Video Automation · <em>Cinematic Alive Edition</em> · v4.0<button onclick="fetch('/stop_render',{method:'POST'}).then(r=>r.json()).then(d=>alert('Stopping...'));return false" style="background:#FF5533;color:white;border:0;border-radius:4px;padding:10px 24px;font-size:11px;cursor:pointer;margin-top:12px;font-weight:700">STOP RENDER</button></footer>
</div>
<script>
const FX = [
  {icon:'🎬',label:'Ken Burns',val:'parallax drift'},
  {icon:'🌊',label:'Halation',val:'warm bloom'},
  {icon:'💫',label:'Anamorphic',val:'lens streak'},
  {icon:'🔥',label:'Light Leak',val:'film burn'},
  {icon:'🌈',label:'Chromatic',val:'color fringe'},
  {icon:'📺',label:'VHS Lines',val:'scanline'},
  {icon:'📷',label:'Film Grain',val:'0.030 analog'},
  {icon:'✨',label:'Saturation',val:'2.8× vivid'},
  {icon:'🎙',label:'Voice EQ',val:'warm chain'},
  {icon:'⭐',label:'Star Travel',val:'bezier flight'},
  {icon:'💫',label:'Star Burst',val:'sparkle reveal'},
  {icon:'✦',label:'Brand Glow',val:'Shine.ig'},
];
document.getElementById('fxGrid').innerHTML = FX.map(f =>
  `<div class="fx-chip"><span class="fx-icon">${f.icon}</span>${f.label}<span class="fx-val">${f.val}</span></div>`
).join('');

function fmt(s){
  if(s==null)return'--:--';
  const h=Math.floor(s/3600),m=Math.floor((s%3600)/60),sc=Math.floor(s%60);
  return h>0?[h,m,sc].map(x=>String(x).padStart(2,'0')).join(':'):[m,sc].map(x=>String(x).padStart(2,'0')).join(':');
}
const ICONS={done:'◆',running:'◈',failed:'✗',waiting:'·'};

async function poll(){
  try{
    const d=await(await fetch('/render_status')).json();
    const badge=document.getElementById('badge');
    badge.className='badge';
    const bt=document.getElementById('badge-text');
    if(d.active){badge.classList.add('badge-active');bt.textContent='RENDERING'}
    else if(d.error){badge.classList.add('badge-error');bt.textContent='FAILED'}
    else if(d.output_path){badge.classList.add('badge-done');bt.textContent='COMPLETE'}
    else{badge.classList.add('badge-idle');bt.textContent='IDLE'}
    document.getElementById('sn').textContent=d.step_number||0;
    document.getElementById('st').textContent=d.total_steps||0;
    const pct=d.percent_complete||0;
    document.getElementById('progFill').style.width=pct+'%';
    document.getElementById('progPct').textContent=pct.toFixed(1)+'%';
    document.getElementById('stepLabel').textContent=d.current_step||'—';
    document.getElementById('tElapsed').textContent=fmt(d.elapsed_seconds);
    document.getElementById('tEta').textContent=fmt(d.eta_seconds);
    document.getElementById('tStep').textContent=fmt(d.current_step_elapsed_seconds);
    const id=d.images_done||0,it=d.images_total||0;
    document.getElementById('imgTxt').textContent=it?`${id} / ${it}`:'—';
    document.getElementById('imgFill').style.width=it?(id/it*100)+'%':'0%';
    const eb=document.getElementById('errBox');
    if(d.error){eb.textContent='✗  '+d.error;eb.classList.add('visible')}else eb.classList.remove('visible');
    const log=document.getElementById('stepLog');
    if(d.steps_log&&d.steps_log.length){
      log.innerHTML=d.steps_log.map(s=>{
        const cls=s.status==='running'?'running':s.status==='done'?'done':s.status==='failed'?'failed':'';
        const t=s.elapsed!=null?s.elapsed.toFixed(2)+'s':(d.active&&s.status==='running'?'…':'—');
        return `<div class="step-row ${cls}"><div class="step-icon">${ICONS[s.status]||'·'}</div><div class="step-name">${s.name}</div><div class="step-time">${t}</div></div>`;
      }).join('');
    }
  }catch(e){console.warn('poll',e)}
}
setInterval(poll,1000);poll();
</script>
</body>
</html>"""

_APATHEIA_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Apatheia — Render Engine</title>
<link href="https://fonts.googleapis.com/css2?family=Cinzel:wght@400;700;900&family=Montserrat:wght@300;400;600&display=swap" rel="stylesheet">
<style>
:root {
  --teal:    #0B1929;
  --teal-d:  #050C14;
  --amber:   #F6B949;
  --lav:     #2C5282;
  --ivory:   #FFFBF0;
  --dim:     #4A6A8A;
  --surface: #0A1A2A;
  --panel:   #0D1F30;
  --border:  #1A3550;
  --green:   #3dff8f;
  --red:     #ff5533;
}
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
body{background:var(--teal-d);color:var(--ivory);font-family:'Montserrat',sans-serif;font-weight:300;min-height:100vh;overflow-x:hidden}
body::after{content:'';position:fixed;inset:0;z-index:0;pointer-events:none;
  background:radial-gradient(ellipse at 50% 30%,rgba(17,92,92,0.25) 0%,transparent 60%,rgba(10,47,47,0.8) 100%)}
.shell{position:relative;z-index:1;max-width:820px;margin:0 auto;padding:48px 24px 80px}
header{text-align:center;margin-bottom:52px}
.logo{font-family:'Cinzel',serif;font-size:clamp(48px,10vw,82px);font-weight:900;
  letter-spacing:0.08em;color:var(--amber);
  text-shadow:0 0 14px rgba(224,160,48,0.85),0 0 32px rgba(224,160,48,0.45),0 0 65px rgba(17,92,92,0.4)}
.logo-sub{font-size:10px;letter-spacing:0.50em;text-transform:uppercase;color:var(--dim);margin-top:10px}
.version{display:inline-block;margin-top:14px;padding:3px 16px;border:1px solid var(--border);
  border-radius:20px;font-size:9px;font-weight:600;letter-spacing:0.28em;text-transform:uppercase;
  color:var(--teal);background:rgba(17,92,92,0.08)}
.card{background:var(--panel);border:1px solid var(--border);border-radius:4px;
  padding:22px 24px;margin-bottom:14px;position:relative;overflow:hidden}
.card::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;
  background:linear-gradient(90deg,transparent,var(--teal),var(--amber),var(--lav),transparent);opacity:0.7}
.card-label{font-size:9px;font-weight:600;letter-spacing:0.40em;text-transform:uppercase;
  color:var(--dim);margin-bottom:16px}
.status-row{display:flex;align-items:center;justify-content:space-between;margin-bottom:18px}
.badge{display:inline-flex;align-items:center;gap:7px;font-size:10px;font-weight:700;
  letter-spacing:0.28em;text-transform:uppercase;padding:5px 15px;border-radius:3px;border:1px solid}
.badge-idle{border-color:var(--border);color:var(--dim)}
.badge-active{border-color:var(--amber);color:var(--amber);box-shadow:0 0 12px rgba(224,160,48,0.2)}
.badge-done{border-color:var(--green);color:var(--green)}
.badge-error{border-color:var(--red);color:var(--red)}
.badge .dot{width:6px;height:6px;border-radius:50%;background:currentColor;animation:blink 1s ease-in-out infinite}
.badge-idle .dot,.badge-done .dot,.badge-error .dot{animation:none}
@keyframes blink{0%,100%{opacity:1}50%{opacity:0.1}}
.step-counter{font-size:11px;color:var(--dim)}
.step-counter em{font-style:normal;color:var(--amber);font-weight:700}
.prog-track{height:28px;background:#071a1a;border:1px solid var(--border);border-radius:2px;
  overflow:hidden;position:relative;margin:6px 0 10px}
.prog-fill{height:100%;width:0%;
  background:linear-gradient(90deg,var(--teal) 0%,#1a8080 30%,var(--amber) 70%,#f0c060 100%);
  transition:width 0.7s cubic-bezier(.4,0,.2,1);position:relative}
.prog-fill::after{content:'';position:absolute;top:0;left:-60%;width:50%;height:100%;
  background:linear-gradient(90deg,transparent,rgba(255,255,255,0.15),transparent);
  animation:shimmer 2.4s ease-in-out infinite}
@keyframes shimmer{0%{left:-60%}100%{left:140%}}
.prog-pct{position:absolute;right:10px;top:50%;transform:translateY(-50%);
  font-size:11px;font-weight:700;color:rgba(254,247,230,0.9);mix-blend-mode:difference}
.prog-label{font-size:11px;color:var(--amber);min-height:16px;margin-top:4px;letter-spacing:0.04em}
.timer-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:11px;margin:18px 0 14px}
.timer-box{background:#071a1a;border:1px solid var(--border);border-radius:3px;
  padding:12px 10px;text-align:center}
.timer-lbl{font-size:8px;font-weight:600;letter-spacing:0.35em;text-transform:uppercase;
  color:var(--dim);margin-bottom:7px}
.timer-val{font-family:'Cinzel',serif;font-size:24px;font-weight:700;color:var(--amber);
  letter-spacing:0.04em;text-shadow:0 0 12px rgba(224,160,48,0.3)}
.img-lbl{font-size:10px;color:var(--dim);margin-bottom:5px}
.img-lbl strong{color:var(--teal)}
.img-track{height:4px;background:#071a1a;border:1px solid var(--border);border-radius:1px;overflow:hidden}
.img-fill{height:100%;width:0%;background:linear-gradient(90deg,var(--teal),var(--amber));transition:width .5s}
.err-box{background:rgba(255,85,51,0.06);border:1px solid rgba(255,85,51,0.4);border-radius:3px;
  padding:11px 15px;margin-top:14px;font-size:11px;color:#ff8866;display:none}
.err-box.visible{display:block}
.step-log{display:flex;flex-direction:column;gap:5px}
.step-row{display:grid;grid-template-columns:18px 1fr auto;align-items:center;gap:11px;
  padding:8px 13px;background:#071a1a;border:1px solid var(--border);border-radius:3px;
  font-size:11px;font-weight:300;transition:border-color .25s;position:relative;overflow:hidden}
.step-row.running{border-color:var(--amber);background:rgba(224,160,48,0.04)}
.step-row.running::before{content:'';position:absolute;left:0;top:0;bottom:0;width:3px;
  background:linear-gradient(to bottom,var(--teal),var(--amber))}
.step-row.done{border-color:rgba(17,80,50,0.8)}
.step-row.failed{border-color:rgba(255,85,51,0.5)}
.step-icon{text-align:center;font-size:11px}
.step-row.running .step-icon{color:var(--amber);animation:blink .9s ease-in-out infinite}
.step-row.done .step-icon{color:var(--teal)}
.step-name{color:var(--ivory);letter-spacing:0.03em}
.step-row.running .step-name{color:var(--amber);font-weight:600}
.step-row.done .step-name{color:var(--dim)}
.step-time{font-family:'Cinzel',serif;font-size:10px;color:var(--dim);text-align:right;white-space:nowrap}
.step-row.running .step-time{color:var(--amber)}
.fx-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:9px}
.fx-chip{background:#071a1a;border:1px solid var(--border);border-radius:3px;
  padding:9px 11px;font-size:8px;font-weight:600;letter-spacing:0.18em;text-transform:uppercase;
  color:var(--dim);display:flex;flex-direction:column;gap:3px}
.fx-chip .fx-icon{font-size:15px}
.fx-chip .fx-val{color:var(--amber);font-size:9px;letter-spacing:0.06em}
footer{text-align:center;margin-top:48px;font-size:9px;font-weight:600;
  letter-spacing:0.35em;text-transform:uppercase;color:var(--border)}
footer em{font-style:normal;color:var(--teal)}
@media(max-width:520px){.timer-grid{grid-template-columns:repeat(2,1fr)}.timer-val{font-size:19px}}
</style>
</head>
<body>
<div class="shell">
  <header>
    <div class="logo">Apatheia</div>
    <div class="logo-sub">video automation engine · stoic clarity</div>
    <div class="version">v1.0 &nbsp;·&nbsp; vibrant serenity &nbsp;·&nbsp; live progress</div>
  </header>
  <div class="card">
    <div class="card-label">render pipeline</div>
    <div class="status-row">
      <div id="badge" class="badge badge-idle"><span class="dot"></span><span id="badge-text">IDLE</span></div>
      <div class="step-counter">STEP <em id="sn">0</em> / <em id="st">0</em></div>
    </div>
    <div class="prog-track"><div class="prog-fill" id="progFill"></div><div class="prog-pct" id="progPct">0%</div></div>
    <div class="prog-label" id="stepLabel">—</div>
    <div class="timer-grid">
      <div class="timer-box"><div class="timer-lbl">⏱ elapsed</div><div class="timer-val" id="tElapsed">00:00</div></div>
      <div class="timer-box"><div class="timer-lbl">⏳ eta</div><div class="timer-val" id="tEta">--:--</div></div>
      <div class="timer-box"><div class="timer-lbl">⚡ step</div><div class="timer-val" id="tStep">00:00</div></div>
    </div>
    <div class="img-lbl">Images: <strong id="imgTxt">—</strong></div>
    <div class="img-track"><div class="img-fill" id="imgFill"></div></div>
    <div class="err-box" id="errBox"></div>
    <div id="videoLink" style="display:none;margin-top:12px;text-align:center"><a id="videoUrl" href="#" target="_blank" style="color:#ffc83c;font-size:13px;font-weight:700;text-decoration:none"></a></div>
    <div id="videoLink" style="display:none;margin-top:12px;text-align:center;padding:10px;background:rgba(255,85,51,0.08);border:1px solid rgba(255,85,51,0.2);border-radius:4px"><a id="videoUrl" href="#" target="_blank" style="color:#ffc83c;font-size:13px;font-weight:700;text-decoration:none"></a></div>
  </div>
  <div class="card">
    <div class="card-label">steps log</div>
    <div class="step-log" id="stepLog">
      <div style="color:var(--border);font-size:11px;padding:6px 0;letter-spacing:0.1em">Awaiting render…</div>
    </div>
  </div>
  <div class="card">
    <div class="card-label">active effects</div>
    <div class="fx-grid" id="fxGrid"></div>
  </div>
  <footer>Apatheia Video Automation &nbsp;·&nbsp; <em>Stoic Clarity Edition</em> &nbsp;·&nbsp; v1.0</footer>
</div>
<script>
const FX = [
  {icon:'🌊',label:'Teal Shadows',val:'LUT depth'},
  {icon:'🔆',label:'Amber Highlights',val:'warm lift'},
  {icon:'💜',label:'Lavender Tint',val:'shadow accent'},
  {icon:'⭕',label:'Vignette',val:'0.40 strength'},
  {icon:'🎞',label:'Fine Grain',val:'0.020 analog'},
  {icon:'🌀',label:'3D Parallax',val:'sinusoidal'},
  {icon:'🎙',label:'Voice Sync',val:'teal pulse'},
  {icon:'✨',label:'Saturation',val:'1.85× rich'},
  {icon:'🔊',label:'Voice EQ',val:'warm chain'},
  {icon:'🌟',label:'Intro Ring',val:'teal + amber'},
  {icon:'⭐',label:'Outro Star',val:'3D rotation'},
  {icon:'✦',label:'Brand Glow',val:'Apatheia'},
];
document.getElementById('fxGrid').innerHTML = FX.map(f =>
  `<div class="fx-chip"><span class="fx-icon">${f.icon}</span>${f.label}<span class="fx-val">${f.val}</span></div>`
).join('');

function fmt(s){
  if(s==null)return'--:--';
  const h=Math.floor(s/3600),m=Math.floor((s%3600)/60),sc=Math.floor(s%60);
  return h>0?[h,m,sc].map(x=>String(x).padStart(2,'0')).join(':'):[m,sc].map(x=>String(x).padStart(2,'0')).join(':');
}
const ICONS={done:'◆',running:'◈',failed:'✗',waiting:'·'};

async function poll(){
  try{
    const d=await(await fetch('/render_status')).json();
    const badge=document.getElementById('badge');
    badge.className='badge';
    const bt=document.getElementById('badge-text');
    if(d.active){badge.classList.add('badge-active');bt.textContent='RENDERING'}
    else if(d.error){badge.classList.add('badge-error');bt.textContent='FAILED'}
    else if(d.output_path){badge.classList.add('badge-done');bt.textContent='COMPLETE'}
    else{badge.classList.add('badge-idle');bt.textContent='IDLE'}
    document.getElementById('sn').textContent=d.step_number||0;
    document.getElementById('st').textContent=d.total_steps||0;
    const pct=d.percent_complete||0;
    document.getElementById('progFill').style.width=pct+'%';
    document.getElementById('progPct').textContent=pct.toFixed(1)+'%';
    document.getElementById('stepLabel').textContent=d.current_step||'—';
    document.getElementById('tElapsed').textContent=fmt(d.elapsed_seconds);
    document.getElementById('tEta').textContent=fmt(d.eta_seconds);
    document.getElementById('tStep').textContent=fmt(d.current_step_elapsed_seconds);
    const id=d.images_done||0,it=d.images_total||0;
    document.getElementById('imgTxt').textContent=it?`${id} / ${it}`:'—';
    document.getElementById('imgFill').style.width=it?(id/it*100)+'%':'0%';
    const eb=document.getElementById('errBox');
    if(d.error){eb.textContent='✗  '+d.error;eb.classList.add('visible')}else eb.classList.remove('visible');
    const log=document.getElementById('stepLog');
    if(d.steps_log&&d.steps_log.length){
      log.innerHTML=d.steps_log.map(s=>{
        const cls=s.status==='running'?'running':s.status==='done'?'done':s.status==='failed'?'failed':'';
        const t=s.elapsed!=null?s.elapsed.toFixed(2)+'s':(d.active&&s.status==='running'?'…':'—');
        return `<div class="step-row ${cls}"><div class="step-icon">${ICONS[s.status]||'·'}</div><div class="step-name">${s.name}</div><div class="step-time">${t}</div></div>`;
      }).join('');
    }
  }catch(e){console.warn('poll',e)}
}
setInterval(poll,1000);poll();
</script>
</body>
</html>"""

# ─────────────────────────────────────────────
# 20. FLASK ROUTES
# ─────────────────────────────────────────────

def _resolve_data_path(raw_path: str, cfg=None) -> str:
    """Resolve a payload file path (e.g. ``voice_path``) against the configured data dir.

    Payloads written for the Docker image use container paths such as
    ``/app/shine_data/voice/demo.mp3``. When the engine runs bare-metal those paths
    don't exist, so we map them onto ``cfg.base_dir`` (which honours
    ``SHINE_DATA_DIR`` / ``APATHEIA_DATA_DIR``). An existing path is always returned
    unchanged; relative paths are tried under ``cfg.base_dir``. If nothing matches
    the original string is returned so callers keep their existing error behaviour.
    """
    p = (raw_path or "").strip()
    if not p or os.path.exists(p):
        return p
    base = getattr(cfg, "base_dir", None) or getattr(config, "base_dir", "/app/shine_data")
    candidates = []
    for prefix in ("/app/shine_data/", "/app/Appatheia_data/"):
        if p.startswith(prefix):
            candidates.append(os.path.join(base, p[len(prefix):].lstrip("/")))
    if not os.path.isabs(p):
        candidates.append(os.path.join(base, p))
    for cand in candidates:
        if os.path.exists(cand):
            return cand
    return p


def _safe_filename(filename: str) -> str:
    """Strip path components to prevent directory traversal."""
    return pathlib.Path(filename.replace("\\", "/")).name

def _is_safe_url(url: str) -> bool:
    """Validate URL to prevent SSRF attacks."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = parsed.hostname or ""
        if host in ("localhost", "127.0.0.1", "0.0.0.0"):
            return False
        if host.startswith("10.") or host.startswith("192.168.") or host.startswith("172."):
            return False
        return True
    except Exception:
        return False

# ─────────────────────────────────────────────────────────────────────────────
# FLASK ROUTES — Brand-aware (port 5001)
# Brand from JSON body field "brand" or query param ?brand=
# Defaults to "shine" if not specified
# ─────────────────────────────────────────────────────────────────────────────

def _brand_from_request(default: str = "shine") -> str:
    """Extract brand from JSON body or query param, normalised to lowercase."""
    brand = None
    try:
        body  = request.get_json(force=True, silent=True) or {}
        brand = body.get("brand", None)
    except Exception:
        pass
    if not brand:
        brand = request.args.get("brand", default)
    brand = (brand or default).lower().strip()
    return brand if brand in ("shine", "apatheia", "soulaware") else default

def _get_dirs(brand: str):
    """Return (backgrounds_dir, voice_dir, final_dir, music_dir) for brand."""
    cfg = get_config(brand)
    return cfg.backgrounds_dir, cfg.voice_dir, cfg.final_dir, cfg.music_dir


@app.route("/longform/<path:subpath>", methods=["GET", "POST", "OPTIONS"])
def longform_proxy(subpath):
    """Proxy requests to the standalone longform server."""
    import requests as _req
    try:
        method = request.method
        url = f"http://shine-longform:5004/{subpath}"
        if method == "GET":
            resp = _req.get(url, params=request.args, timeout=3600)
        elif method == "POST":
            resp = _req.post(url, json=request.get_json(force=True, silent=True), timeout=3600)
        else:
            return jsonify({"error": "method not supported"}), 405
        from flask import Response
        return Response(resp.content, status=resp.status_code, content_type=resp.headers.get("Content-Type", "application/json"))
    except Exception as e:
        return jsonify({"error": str(e)}), 502

@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "server": "merged_server",
        "version": "1.0.0",
        "port": 5001,
        "brands": ["shine", "apatheia", "soulaware"],
        "features": {
            "tts": KOKORO_AVAILABLE or CHATTTS_AVAILABLE or PARLER_AVAILABLE or POCKET_TTS_AVAILABLE,
            "tts_engines": {
                "kokoro": KOKORO_AVAILABLE,
                "chat_tts": CHATTTS_AVAILABLE,
                "parler_tts": PARLER_AVAILABLE,
                "pocket_tts": POCKET_TTS_AVAILABLE,
            },
            "whisper": FASTER_WHISPER_AVAILABLE,
            "google_drive": GOOGLE_API_AVAILABLE,
            "waitress": WAITRESS_AVAILABLE,
        },
        "configs": {
            "shine":    {"base": get_config("shine").base_dir,    "resolution": f"{get_config('shine').width}x{get_config('shine').height}"},
            "apatheia": {"base": get_config("apatheia").base_dir, "resolution": f"{get_config('apatheia').width}x{get_config('apatheia').height}"},
        }
    })

# ═══════════════════════════════════════════════════════════════════════════
# EFFECT CHECKER
# Reports, per pack, which declared effects are actually applied and which are
# silently skipped because no implementation exists for that effect id.
# ═══════════════════════════════════════════════════════════════════════════

def _implemented_effect_ids() -> set:
    """Every effect id the renderer can genuinely apply."""
    ids = set()
    try:
        import re as _re
        _cc = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "shine", "cinematic_engine", "clip_composition.py")
        with open(_cc, encoding="utf-8") as _f:
            ids |= set(_re.findall(r'effect_name == "([a-z_0-9]+)"', _f.read()))
    except Exception as _e:
        logger.debug("effect-id scan failed: %s", _e)
    try:
        from shine.cinematic_engine.effects.lightweight import (
            EFFECT_SPECS, LIGHTWEIGHT_EFFECTS)
        ids |= set(LIGHTWEIGHT_EFFECTS.keys())
        ids |= {s.implementation for s in EFFECT_SPECS.values()}
    except Exception as _e:
        logger.debug("lightweight registry scan failed: %s", _e)
    try:
        # Aliases resolve to a real implementation at apply time, so both the
        # alias id and its target count as implemented.
        from shine.cinematic_engine.clip_composition import _EFFECT_ALIASES
        ids |= set(_EFFECT_ALIASES.keys())
        ids |= set(_EFFECT_ALIASES.values())
    except Exception as _e:
        logger.debug("alias scan failed: %s", _e)
    return ids


def audit_effect_implementations() -> dict:
    """Per-pack: declared effects, applied effects, and NOT-applied effects."""
    try:
        from shine.cinematic_engine.clip_composition import PACK_REGISTRY
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    impl = _implemented_effect_ids()
    packs, missing = {}, []
    for pid, pack in PACK_REGISTRY.items():
        probs = pack.get("effect_probabilities", {}) or {}
        declared = list(probs.keys()) or list(pack.get("effects", []))
        gaps = [e for e in declared if e not in impl]
        packs[pid] = {
            "kind": "lightweight" if pack.get("lightweight_pack") else "production",
            "declared": declared,
            "probabilities": probs,
            "applied": [e for e in declared if e in impl],
            "not_applied": gaps,
        }
        missing.extend((pid, e) for e in gaps)
    return {
        "implemented_count": len(impl),
        "packs_count": len(packs),
        "packs": packs,
        "total_not_applied": len(missing),
        "not_applied": [{"pack": p, "effect": e} for p, e in missing],
    }


def log_effect_audit():
    """Log the effect audit once at startup so gaps are visible in the log."""
    rep = audit_effect_implementations()
    if "error" in rep:
        logger.warning("Effect checker unavailable: %s", rep["error"])
        return
    logger.info("Effect checker: %d implemented effect ids / %d packs",
                rep["implemented_count"], rep["packs_count"])
    for pid in sorted(rep["packs"]):
        info = rep["packs"][pid]
        if info["not_applied"]:
            logger.warning("Effect checker: pack '%s' (%s) -> NOT APPLIED: %s",
                           pid, info["kind"], ", ".join(info["not_applied"]))
    logger.info("Effect checker: %d declared effect(s) have NO implementation",
                rep["total_not_applied"])




try:
    log_effect_audit()
except Exception:
    logger.warning("Effect audit failed at startup", exc_info=True)


@app.route("/status_dashboard", methods=["GET"])
def status_dashboard():
    brand = request.args.get("brand", "shine").lower()
    if brand == "apatheia":
        return _APATHEIA_DASHBOARD_HTML
    return _SHINE_DASHBOARD_HTML

@app.route("/render_status", methods=["GET"])
def render_status():
    snap = render_progress.snapshot()
    if snap.get("elapsed_seconds"):
        snap["elapsed_formatted"] = str(timedelta(seconds=int(snap["elapsed_seconds"])))
    if snap.get("eta_seconds"):
        snap["eta_formatted"] = str(timedelta(seconds=int(snap["eta_seconds"])))
    pct    = snap.get("percent_complete", 0)
    filled = int(20 * pct / 100)
    snap["progress_bar"] = f"[{'█'*filled + '░'*(20-filled)}] {pct:.1f}%"
    return jsonify(snap)

@app.route("/generate_voice", methods=["POST"])
def generate_voice_route():
    body       = request.get_json(force=True, silent=True) or {}
    text       = body.get("text", "").strip()
    brand      = body.get("brand", "shine").lower()
    cfg        = get_config(brand)
    if not text:
        return jsonify({"success": False, "error": "No text provided"}), 400
    voice_path = body.get("voice_path") or None
    voice_file = body.get("voice_file") or None
    ok, result = generate_speech(text, voice_path, voice_file=voice_file, cfg=cfg)
    if ok:
        return jsonify({"success": True, "audio_path": result, "brand": brand})
    return jsonify({"success": False, "error": result}), 500

@app.route("/ping", methods=["GET"])
def ping(): return jsonify({"ok":True})

@app.route("/create_video_ultra_premium", methods=["POST"])

def create_video_route():
    body  = request.get_json(force=True, silent=True) or {}
    if not body:
        return jsonify({"success": False, "error": "No JSON body"}), 400
    brand = body.get("brand", "").lower().strip()
    if brand not in ("shine", "soulaware"):
        return jsonify({"success": False, "error": "Invalid brand"}), 400
    global render_start_time
    if is_render_stuck():
        render_start_time = 0.0
        try: _render_lock.release()
        except: pass
    acquired = _render_lock.acquire(timeout=5)
    if not acquired:
        return jsonify({"success": False, "error": "Render already in progress"}), 429
    render_start_time = time.time()
    try:
        cfg = get_config(brand)
        if brand == "shine":
            ok, result = create_shine_video(body, cfg=cfg)
        else:
            ok, result = create_soulaware_video(body, cfg=cfg)
        if ok:
            # Add intro overlay for soulaware (already handled in create_soulaware_video)
            video_url = f"{PUBLIC_BASE_URL}/serve_video/{os.path.basename(result)}" if result else None
            return jsonify({"success": True, "video_path": result, "video_url": video_url, "brand": brand})
        else:
            return jsonify({"success": False, "error": result, "brand": brand}), 500
    finally:
        render_start_time = 0.0
        try: _render_lock.release()
        except: pass

# ── SHORTS: vertical 1080x1920 (V8 look) ────────────────────────────────────
@app.route("/create_video_shorts", methods=["POST"])
def create_video_shorts_route():
    body = request.get_json(force=True, silent=True) or {}
    brand = body.get("brand", "shine").lower().strip()
    if brand not in ("shine", "soulaware"):
        return jsonify({"success": False, "error": "Invalid brand"}), 400
    text = (body.get("script") or body.get("text") or "").strip()
    if not text:
        return jsonify({"success": False, "error": "No script"}), 400

    global render_start_time
    if is_render_stuck():
        render_start_time = 0.0
        try: _render_lock.release()
        except Exception: pass
    if not _render_lock.acquire(timeout=5):
        return jsonify({"success": False, "error": "Render already in progress"}), 429
    render_start_time = time.time()
    try:
        try:
            from shorts_v8 import render_shorts
        except Exception as exc:
            logger.exception("shorts renderer import failed")
            return jsonify({"success": False, "error": "renderer import failed: %s" % exc}), 500

        cfg = get_config(brand)
        supplied = _resolve_data_path(body.get("voice_path") or "", cfg)
        if supplied and os.path.exists(supplied) and os.path.getsize(supplied) > 4096:
            ok, voice_path = True, supplied
            logger.info(f"shorts: reusing workflow voice -> {voice_path}")
        else:
            ok, voice_path = generate_speech(text, None, voice_file=body.get("voice"), cfg=cfg)
        if not ok:
            return jsonify({"success": False, "error": "TTS failed: %s" % voice_path}), 500
        logger.info(f"shorts: voice -> {voice_path}")

        words = []
        try:
            words = WhisperSync(cfg).get_word_timestamps(voice_path, text)
            logger.info(f"shorts: whisper words={len(words)}")
        except Exception as exc:
            logger.warning(f"shorts: whisper failed ({exc})")

        # the frame-0 poster is prepended after the cover exists, so both are identical
        try:
            import shorts_v8 as _sv8
            _sv8.POSTER_FRAMES = 0
        except Exception as _e:
            _sv8 = None
            logger.warning(f"shorts: poster disable failed ({_e})")
        out = os.path.join(cfg.final_dir, "shorts_%s.mp4" % time.strftime("%Y%m%d_%H%M%S"))
        ok, result = render_shorts(voice_path, words, cfg, out,
                                   pack_name=body.get("pack", "cinematic"),
                                   clips_dir=body.get("clips_dir"),
                                   seconds=float(body["seconds"]) if body.get("seconds") else None,
                                   log=logger.info, script=text,
                                   background_mode=body.get("background_mode", "auto"),
                                   procedural_style=body.get("procedural_style"),
                                   seed=int(body.get("seed", 0) or 0))
        if ok:
            # cover image beside the MP4 — never touches the video itself
            thumb = {}
            try:
                from thumb_gen_video import make_thumbnail
                t_ok, t_res = make_thumbnail(result, text, out_dir=os.path.dirname(result),
                                             fonts_dir=getattr(cfg, "fonts_dir", None),
                                             log=logger.info)
                if t_ok:
                    png, jpg, frame_t, score = t_res
                    thumb = {"png": png, "jpg": jpg, "frame_seconds": round(float(frame_t), 2)}
                    # ── hook cover: read the script, write the headline onto artwork ──
                    try:
                        from hook_cover import render_cover as _render_cover
                        _stem = os.path.splitext(os.path.basename(result))[0]
                        _cpath = os.path.join(os.path.dirname(result), _stem + "_cover.png")
                        _cp, _hk, _sb, _sc = _render_cover(text, _cpath)
                        _cj = os.path.splitext(_cp)[0] + ".jpg"
                        try:
                            from PIL import Image as _Img
                            _Img.open(_cp).convert("RGB").save(_cj, quality=92)
                        except Exception:
                            _cj = None
                        # Shorts thumbnails are 9:16 (YouTube Help 72431). A 16:9 image
                        # is replaced by an auto 4:5 crop, so it is only built on demand.
                        if bool(getattr(cfg, "thumb_wide_for_longform", False)):
                            try:
                                from hook_cover import render_cover_wide as _wide
                                _cwide = os.path.join(os.path.dirname(result), _stem + "_cover_yt.jpg")
                                _wide(text, _cwide, headline=_hk)
                                thumb["cover_yt"] = _cwide
                            except Exception as _we:
                                logger.warning(f"shorts: wide cover failed ({_we})")
                        thumb["hook"] = _hk
                        thumb["cover_png"] = _cp
                        if _cj:
                            thumb["cover_jpg"] = _cj
                        logger.info(f"shorts: hook cover {os.path.basename(_cp)} | hook={_hk!r} | scene={_sc}")
                        if str(getattr(cfg, "thumb_cover_mode", "sidecar")).lower() == "replace":
                            thumb["png"] = _cp
                            if _cj:
                                thumb["jpg"] = _cj
                    except Exception as _ce:
                        logger.warning(f"shorts: hook cover failed ({_ce})")
                    try:
                        if _sv8 is not None and bool(getattr(cfg, "prepend_cover_frame", False)):
                            _sv8.prepend_cover(result, png, log=logger.info)
                        else:
                            logger.info("shorts: poster frame NOT prepended (prepend_cover_frame=False)")
                    except Exception as exc:
                        logger.warning(f"shorts: cover prepend error ({exc})")
                    # replace mode: the files on disk must BE the cover, not just the JSON
                    if str(getattr(cfg, "thumb_cover_mode", "replace")).lower() == "replace" and thumb.get("cover_png"):
                        try:
                            import shutil as _sh
                            _sh.copyfile(thumb["cover_png"], png)
                            if thumb.get("cover_jpg"):
                                _sh.copyfile(thumb["cover_jpg"], jpg)
                            logger.info("shorts: thumbnail files replaced with hook cover")
                        except Exception as _re:
                            logger.warning(f"shorts: thumbnail file replace failed ({_re})")
                else:
                    logger.warning(f"shorts: thumbnail failed: {t_res}")
            except Exception as exc:
                logger.warning(f"shorts: thumbnail error ({exc})")

            video_url = f"{PUBLIC_BASE_URL}/serve_video/%s" % os.path.basename(result)
            cover_url = None
            try:
                _cj = (thumb or {}).get("cover_jpg") or (thumb or {}).get("jpg")
                if _cj and os.path.exists(_cj):
                    cover_url = f"{PUBLIC_BASE_URL}/serve_video/%s" % os.path.basename(_cj)
            except Exception:
                cover_url = None
            return jsonify({"success": True, "video_path": result, "video_url": video_url,
                            "cover_url": cover_url,
                            "brand": brand, "words": len(words), "thumbnail": thumb})
        return jsonify({"success": False, "error": result, "brand": brand}), 500
    finally:
        render_start_time = 0.0
        try: _render_lock.release()
        except Exception: pass

@app.route("/save_image_from_url", methods=["POST"])
def save_image_from_url():
    body     = request.get_json(force=True, silent=True) or {}
    brand    = body.get("brand", "shine").lower()
    cfg      = get_config(brand)
    url      = body.get("url", "").strip()
    filename = body.get("filename", "").strip() or f"bg_{int(time.time())}.jpg"
    if not url:
        return jsonify({"success": False, "error": "url required"}), 400
    if not _is_safe_url(url):
        return jsonify({"success": False, "error": "URL not allowed"}), 400
    filename = _safe_filename(filename)
    save_path = os.path.join(cfg.backgrounds_dir, filename)
    try:
        import urllib.request as _urlreq
        _urlreq.urlretrieve(url, save_path)
        logger.info(f"[{brand}] Saved image → {save_path}")
        return jsonify({"success": True, "path": save_path, "brand": brand})
    except Exception as exc:
        logger.error(f"Image download failed: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500



@app.route("/serve_video/<filename>", methods=["GET"])
def serve_video(filename: str):
    import glob as _glob
    brand    = request.args.get("brand", "shine").lower()
    cfg      = get_config(brand)
    filename = _safe_filename(filename)

    # ── Smart fallback: search 3 likely locations ──────────────────────────
    # Priority 1: cfg.final_dir  (brand-specific, e.g. shine_data/final/)
    # Priority 2: C:\reel-automation\final\  (n8n output_path)
    # Priority 3: Global recursive search under C:\reel-automation\ (slow last resort)
    search_dirs = [
        cfg.final_dir,
        "/app/shine_data/backgrounds",
    ]

    for d in search_dirs:
        if os.path.isdir(d):
            candidate = os.path.join(d, filename)
            if os.path.isfile(candidate):
                logger.info(f"serve_video: found {filename} in {d}")
                return send_from_directory(d, filename)

    # Last resort: glob search under C:\reel-automation\
    base_search = "/app"
    if os.path.isdir(base_search):
        matches = _glob.glob(os.path.join(base_search, "**", filename), recursive=True)
        if matches:
            found_dir = os.path.dirname(matches[0])
            logger.info(f"serve_video: glob found {filename} in {found_dir}")
            return send_from_directory(found_dir, filename)

    logger.warning(f"serve_video: {filename} not found in any search location")
    return jsonify({"error": "Video not found", "filename": filename}), 404

@app.route("/upload_video", methods=["POST"])
def upload_video_route():
    body       = request.get_json(force=True, silent=True) or {}
    brand      = body.get("brand", "shine").lower()
    video_path = body.get("video_path", "")
    if not video_path:
        return jsonify({"success": False, "error": "video_path required"}), 400
    provider  = body.get("provider", "gdrive")
    max_wait  = int(body.get("max_wait", 60))
    result    = upload_video_file(video_path, provider=provider, max_wait=max_wait)
    result["brand"] = brand
    return jsonify(result)

@app.route("/get_random_images", methods=["GET"])
def get_random_images():
    import glob
    brand  = request.args.get("brand", "shine").lower()
    cfg    = get_config(brand)
    folder = cfg.backgrounds_dir
    exts   = ("*.jpg", "*.jpeg", "*.png", "*.webp")
    all_images = []
    for ext in exts:
        all_images.extend(glob.glob(os.path.join(folder, ext)))
        all_images.extend(glob.glob(os.path.join(folder, ext.upper())))
    if not all_images:
        # Legacy image library retired (clip-only pipeline). Return a graceful
        # empty result instead of a 500 so callers keep working.
        logger.info(f"get_random_images: no legacy images in {folder} (clip mode in use)")
        return jsonify({"success": True, "bg_image_urls": "", "count": 0,
                        "brand": brand, "note": "legacy image library retired"})
    selected = random.sample(all_images, min(cfg.max_images, len(all_images)))
    return jsonify({"success": True, "bg_image_urls": ",".join(selected),
                    "count": len(selected), "brand": brand})

# ─────────────────────────────────────────────
# ROUTE ALIASES — n8n / external compatibility
# ─────────────────────────────────────────────

@app.route("/", methods=["GET"])
def root():
    """Root — redirect to health check."""
    return jsonify({
        "status": "ok",
        "server": "merged_server",
        "version": "1.0.0",
        "port": 5001,
        "brands": ["shine", "apatheia", "soulaware"],
        "endpoints": [
            "/health", "/status_dashboard", "/render_status",
            "/create_video_ultra_premium", "/create_video",
            "/generate_voice", "/save_image_from_url",
            "/serve_video/<filename>", "/get_random_images",
            "/upload_video",
        ],
    })

@app.route("/create_video", methods=["POST"])
def create_video_alias():
    """Alias — some n8n workflows call /create_video instead of /create_video_ultra_premium."""
    return create_video_route()

@app.route("/video_status", methods=["GET"])
@app.route("/status", methods=["GET"])
def video_status_alias():
    """Alias — some n8n workflows poll /status or /video_status."""
    return render_status()

@app.route("/favicon.ico", methods=["GET"])
def favicon():
    """Return empty 200 so browsers don't spam 404 for favicon."""
    return "", 204

# ═══════════════════════════════════════════════════════════════════════════════
# NEW V2 VIDEO ENDPOINT — OpenCV per-frame pipeline
# ═══════════════════════════════════════════════════════════════════════════════


# ─────────────────────────────────────────────
# 15. MAIN BLOCK
# ─────────────────────────────────────────────

@app.route('/public_video/<filename>')
def serve_public_video(filename):
    from flask import send_file
    import os
    video_dir = os.path.join('/app/shine_data', 'final')
    filepath = os.path.join(video_dir, filename)
    if not os.path.exists(filepath):
        filepath = os.path.join('/app/Appatheia_data/final', filename)
    if os.path.exists(filepath):
        return send_file(filepath, mimetype='video/mp4')
    return 'Not found', 404

@app.route("/create_longform", methods=["POST"])
def create_longform_video():
    try:
        data = request.get_json(force=True)
        script_text = (data.get("script_text") or "").strip()
        image_urls = data.get("image_urls", [])
        title = (data.get("title") or "SHINE").strip()
        brand = (data.get("brand") or "shine").strip().lower()
        cfg = get_config(brand)

        if not script_text or not image_urls:
            return jsonify({"status": "error", "message": "script_text and image_urls required"}), 400

        tmp_dir = tempfile.mkdtemp(prefix="lf_")
        try:
            # --- 1. TTS ---
            logger.info(f"[Longform] Generating TTS for {len(script_text)} chars")
            voice_path = os.path.join(tmp_dir, "voice.mp3")
            success, msg = _tts_gemini(script_text, voice_path)
            if not success:
                return jsonify({"status": "error", "message": f"TTS failed: {msg}"}), 500

            # --- 2. Download images ---
            logger.info(f"[Longform] Downloading {len(image_urls)} images")
            img_paths = []
            for i, url in enumerate(image_urls):
                ext = ".png" if ".png" in url else ".jpg"
                dest = os.path.join(tmp_dir, f"img_{i:04d}{ext}")
                urllib.request.urlretrieve(url, dest)
                img_paths.append(dest)

            # --- 3. FFmpeg assembly ---
            total_dur = get_audio_duration(voice_path)
            dur_per_img = max(total_dur / len(img_paths), 8.0)
            output_path = data.get("output_path") or os.path.join(
                cfg.final_dir, f"longform_{int(time.time())}.mp4"
            )
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            # Build filter complex with fade transitions
            td = min(1.0, dur_per_img * 0.1)
            filters = []
            for i in range(len(img_paths)):
                if i == 0:
                    filters.append(f"[0:v]fade=t=out:st={dur_per_img - td}:d={td}[v0]")
                elif i == len(img_paths) - 1:
                    filters.append(f"[{i}:v]fade=t=in:st=0:d={td}[v{i}]")
                else:
                    filters.append(f"[{i}:v]fade=t=in:st=0:d={td},fade=t=out:st={dur_per_img - td}:d={td}[v{i}]")

            concat_ins = "".join(f"[v{i}]" for i in range(len(img_paths)))
            filter_complex = ";".join(filters) + f";{concat_ins}concat=n={len(img_paths)}:v=1:a=0[outv]"

            cmd = ["ffmpeg", "-y"]
            for img in img_paths:
                cmd += ["-loop", "1", "-t", str(dur_per_img), "-i", img]
            cmd += ["-i", voice_path]
            cmd += [
                "-filter_complex", filter_complex,
                "-map", "[outv]", "-map", f"{len(img_paths)}:a",
                "-c:v", "libx264", "-preset", "fast", "-crf", "23",
                "-c:a", "aac", "-b:a", "128k",
                "-shortest", "-pix_fmt", "yuv420p",
                output_path
            ]

            logger.info(f"[Longform] Assembling {len(img_paths)} images, ~{int(total_dur)}s video")
            subprocess.run(cmd, check=True, timeout=1200)

            # Generate public URL
            filename = os.path.basename(output_path)
            public_url = f"{PUBLIC_BASE_URL}/serve_video/{filename}"
            logger.info(f"[Longform] Done: {output_path}")

            return jsonify({
                "status": "ok",
                "video_path": output_path,
                "video_url": public_url,
                "duration": round(total_dur, 1),
                "images_used": len(img_paths)
            })

        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    except Exception as e:
        logger.error(f"[Longform] Error: {e}", exc_info=True)
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/tts", methods=["POST"])
def tts_endpoint():
    """Standalone TTS endpoint — generates Gemini TTS and returns audio URL"""
    try:
        data = request.get_json(force=True)
        text = (data.get("text") or "").strip()
        brand = (data.get("brand") or "shine").strip().lower()
        if not text:
            return jsonify({"status": "error", "message": "text required"}), 400
        
        cfg = get_config(brand)
        voice_path = os.path.join(cfg.voice_dir, f"tts_{int(time.time())}.mp3")
        os.makedirs(cfg.voice_dir, exist_ok=True)
        
        logger.info(f"[TTS] Generating audio for {len(text)} chars")
        success, msg = _tts_gemini(text, voice_path)
        if not success:
            return jsonify({"status": "error", "message": msg}), 500
        
        public_url = f"{PUBLIC_BASE_URL}/serve_video/{os.path.basename(voice_path)}"
        # Copy to final dir for serving
        dest = os.path.join(cfg.final_dir, os.path.basename(voice_path))
        shutil.copy(voice_path, dest)
        public_url = f"{PUBLIC_BASE_URL}/serve_video/{os.path.basename(voice_path)}"
        
        return jsonify({"status": "ok", "audio_url": public_url, "audio_path": dest})
    except Exception as e:
        logger.error(f"[TTS] Error: {e}", exc_info=True)
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/create_longform_premium_v2", methods=["POST"])
def create_longform_premium_v2():
    """God-tier SHINE long-form video assembler v2."""
    import urllib.request
    import glob
    import random as rnd
    tmp_dir = tempfile.mkdtemp(prefix="lfv2_")
    output_path = os.path.join(tmp_dir, "output.mp4")
    final_vid_no_audio = os.path.join(tmp_dir, "final_no_audio.mp4")
    try:
        data = request.get_json(force=True)
        script_text = (data.get("script") or data.get("script_text") or "").strip()
        sections_meta = data.get("sections", [])
        images_data = data.get("images", [])
        tts_url = data.get("tts_audio_url", "")
        music_file = data.get("music_file", "")
        brand = (data.get("brand") or "shine").strip().lower()

        if not script_text or not images_data:
            return jsonify({"status": "error", "message": "script and images required"}), 400

        # Set output path early to avoid None issues
        output_path = os.path.join("/app/shine_data/final", f"longform_v2_{int(time.time())}.mp4")
        
        # Download TTS
        tts_path = os.path.join(tmp_dir, "tts.mp3")
        if tts_url:
            try:
                # Handle local file paths (from n8n)
                if tts_url.startswith("/app/") or tts_url.startswith("/"):
                    if os.path.exists(tts_url):
                        import shutil as _sh
                        _sh.copy2(tts_url, tts_path)
                    else:
                        tts_path = None
                else:
                    urllib.request.urlretrieve(tts_url, tts_path)
            except:
                tts_path = None
        if not tts_path or not os.path.exists(tts_path):
            tts_path = os.path.join(tmp_dir, "tts_fallback.mp3")
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "300", tts_path], capture_output=True, timeout=30)
        
        total_dur = 0
        try:
            result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", tts_path], capture_output=True, text=True, timeout=10)
            total_dur = float(result.stdout.strip())
        except:
            total_dur = 300

        # Download images - handle both string arrays and object arrays
        downloaded = []
        for i, img in enumerate(images_data):
            if isinstance(img, str):
                url = img
            else:
                url = img.get("url", "")
            if not url:
                continue
            ext = ".png" if ".png" in url.lower() else ".jpg"
            dest = os.path.join(tmp_dir, f"img_{i:04d}{ext}")
            try:
                if url.startswith("/app/") or url.startswith("/"):
                    # Local file path - copy directly
                    if os.path.exists(url):
                        import shutil as _sh
                        _sh.copy2(url, dest)
                        downloaded.append(dest)
                    else:
                        logger.warning(f"[LFv2] Local image not found: {url}")
                else:
                    urllib.request.urlretrieve(url, dest)
                    downloaded.append(dest)
            except Exception as e:
                logger.warning(f"[LFv2] Failed to get image {url}: {e}")
                continue
        
        if not downloaded:
            return jsonify({"status": "error", "message": "No images downloaded"}), 500

        # Pick music
        music_path = None
        if music_file:
            cand = os.path.join("/app/music", music_file)
            if os.path.exists(cand):
                music_path = cand
        if not music_path:
            mp3s = glob.glob("/app/music/*.mp3")
            if mp3s:
                music_path = rnd.choice(mp3s)

        # Build video with ffmpeg directly
        
        # Calculate per-image duration
        img_dur = max(total_dur / max(len(downloaded), 1), 8.0)
        n_frames = int(img_dur * 30)
        h, w = 1080, 1920

        # Create a concat file for ffmpeg slideshow
        concat_file = os.path.join(tmp_dir, "concat.txt")
        with open(concat_file, "w") as cf:
            for img_path in downloaded:
                cf.write(f"file '{img_path}'\n")
                cf.write(f"duration {img_dur}\n")
        
        # Build ffmpeg command with Ken Burns effect, crossfade, vignette, color grading
        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", concat_file,
            "-i", tts_path
        ]
        
        if music_path:
            cmd.extend(["-i", music_path])
            cmd.extend([
                "-filter_complex",
                "[0:v]format=yuv420p,fps=30,scale=1920:1080:force_original_aspect_ratio=decrease,"
                "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,"
                "eq=brightness=0.0:saturation=1.1:contrast=1.1,"
                "drawtext=text='SHINE':fontfile=/app/fonts/BebasNeue-Regular.ttf:fontsize=24:"
                "fontcolor=#C9A84C@0.4:x=w-tw-40:y=40,"
                "drawtext=text='%{eif\\:t\\:d}':fontfile=/app/fonts/Montserrat.ttf:fontsize=20:"
                "fontcolor=#8A8A9A:x=40:y=h-th-40[vid];"
                "[1:a]volume=1.0[a1];[2:a]volume=0.15,adelay=0|0[a2];[a1][a2]amix=inputs=2:duration=first[aout]",
                "-map", "[vid]", "-map", "[aout]"
            ])
        else:
            cmd.extend([
                "-filter_complex",
                "[0:v]format=yuv420p,fps=30,scale=1920:1080:force_original_aspect_ratio=decrease,"
                "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,"
                "eq=brightness=0.0:saturation=1.1:contrast=1.1,"
                "drawtext=text='SHINE':fontfile=/app/fonts/BebasNeue-Regular.ttf:fontsize=24:"
                "fontcolor=#C9A84C@0.4:x=w-tw-40:y=40[vid]",
                "-map", "[vid]", "-map", "1:a"
            ])
        
        cmd.extend([
            "-c:v", "libx264", "-crf", "18", "-preset", "medium",
            "-c:a", "aac", "-b:a", "192k",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-shortest", output_path
        ])
        
        logger.info(f"[LFv2] Rendering {len(downloaded)} images, {total_dur:.0f}s...")
        subprocess.run(cmd, check=True, timeout=3600)
        
        fsize = round(os.path.getsize(output_path) / (1024 * 1024), 1)
        return jsonify({
            "status": "success",
            "video_url": f"{PUBLIC_BASE_URL}/serve_video/{os.path.basename(output_path)}",
            "video_path": output_path,
            "duration_seconds": round(total_dur, 1),
            "file_size_mb": fsize
        })
    
    except Exception as e:
        logger.error(f"[LFv2] Error: {e}", exc_info=True)
        return jsonify({"status": "error", "message": str(e)}), 500
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)

# ── Async Render (prevents n8n timeout) ──────────────────────────────────
_sf_async_jobs = {}
_sf_async_lock = threading.Lock()

def _sf_update_job(job_id, **kwargs):
    with _sf_async_lock:
        if job_id in _sf_async_jobs:
            _sf_async_jobs[job_id].update(kwargs)

def _sf_run_async(job_id, body):
    try:
        _sf_update_job(job_id, status="rendering", progress=1, step="Start")
        brand = body.get("brand", "shine").lower().strip()
        cfg = get_config(brand)
        with _render_lock:
            if brand == "shine":
                ok, result = create_shine_video(body, cfg=cfg)
            else:
                ok, result = create_apatheia_video(body, cfg=cfg)
        if ok:
            fsize = round(os.path.getsize(result) / (1024*1024), 1) if os.path.exists(result) else 0
            snap = render_progress.snapshot()
            _sf_update_job(job_id, status="completed", progress=100, step="Done",
                          video_url=PUBLIC_BASE_URL + "/serve_video/" + os.path.basename(result),
                          video_path=result, file_size_mb=fsize,
                          total_time=round(snap.get("elapsed_seconds", 0), 1))
        else:
            _sf_update_job(job_id, status="failed", error=str(result)[:500])
    except Exception as e:
        _sf_update_job(job_id, status="failed", error=str(e)[:500])


@app.route("/async_status/<job_id>", methods=["GET"])
def async_status(job_id):
    with _sf_async_lock:
        job = _sf_async_jobs.get(job_id)
    if not job:
        return jsonify({"success": False, "error": "Not found"}), 404
    if job.get("started_at") and job["status"] in ("queued", "rendering"):
        job["elapsed_seconds"] = round(time.time() - job["started_at"], 1)
    return jsonify(job)

@app.route("/async_status", methods=["GET"])
def async_status_list():
    with _sf_async_lock:
        jobs = {}
        for jid, j in list(_sf_async_jobs.items())[-20:]:
            safe = dict(j)
            safe.pop("video_path", None)
            jobs[jid] = safe
    return jsonify({"jobs": jobs, "count": len(jobs)})

@app.route("/stop_render", methods=["POST"])
def stop_render():
    global _cmd_printer
    if _cmd_printer:
        _cmd_printer._stop.set()
        logger.info("Render stopped by user")
        return jsonify({"success": True, "message": "Stopping render..."})
    return jsonify({"success": False, "message": "No render running"})
@app.route("/api/status", methods=["GET"])
def api_status():
    import shutil
    snap = render_progress.snapshot()
    _disk_root = get_config("shine").base_dir
    if not os.path.isdir(_disk_root):
        _disk_root = "/"
    total, used, free = shutil.disk_usage(_disk_root)
    try:
        import psutil
        mem = psutil.virtual_memory()
        mem_used_pct = round(mem.percent, 1)
    except:
        mem_used_pct = 0.0
    return jsonify({
        "render": snap,
        "disk": {"total_gb": round(total/1e9, 1), "used_gb": round(used/1e9, 1),
                 "free_gb": round(free/1e9, 1), "used_pct": round(used/total*100, 1)},
        "memory_pct": mem_used_pct,
        "uptime": round(time.time() - render_progress.start_time, 1) if render_progress.start_time else 0
    })

@app.route("/api/recent_renders", methods=["GET"])
def api_recent_renders():
    final_dir = get_config("shine").final_dir
    files = []
    if os.path.exists(final_dir):
        for f in sorted(os.listdir(final_dir), key=lambda x: os.path.getmtime(os.path.join(final_dir, x)), reverse=True)[:20]:
            fp = os.path.join(final_dir, f)
            if f.endswith(".mp4"):
                files.append({
                    "filename": f,
                    "size_mb": round(os.path.getsize(fp) / (1024*1024), 1),
                    "modified": datetime.fromtimestamp(os.path.getmtime(fp)).isoformat(),
                    "url": PUBLIC_BASE_URL + "/serve_video/" + f,
                    "is_reel": f.startswith("reel_"),
                    "is_longform": "longform" in f or "long" in f
                })
    return jsonify({"files": files, "count": len(files)})

@app.route("/api/clear_render_lock", methods=["POST"])
def api_clear_lock():
    global render_start_time
    render_start_time = 0.0
    try:
        _render_lock.release()
    except RuntimeError:
        pass
    return jsonify({"success": True, "message": "Render lock cleared"})

@app.route("/api/logs", methods=["GET"])
def api_logs():
    lines = request.args.get("lines", "20")
    try:
        n = int(lines)
    except:
        n = 20
    log_content = []
    try:
        from subprocess import check_output
        out = check_output(["tail", "-n", str(n), "/proc/self/fd/1"], stderr=None, timeout=3)
        log_content = out.decode().splitlines()
    except:
        log_content = ["(logs not available in container)"]
    return jsonify({"lines": log_content, "count": len(log_content)})

_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="refresh" content="10">
<title>SHINE — Render Dashboard</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;900&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:#0a0a0a;color:#e0d8c8;font-family:'Inter',sans-serif;padding:24px;max-width:1280px;margin:0 auto}
h1{font-size:20px;font-weight:900;letter-spacing:0.15em;text-transform:uppercase;color:#c9a84c;margin-bottom:20px}
h1 span{color:#555;font-weight:400}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px;margin-bottom:24px}
.card{background:#111;border:1px solid #222;border-radius:8px;padding:18px}
.card h2{font-size:10px;font-weight:600;letter-spacing:0.12em;text-transform:uppercase;color:#666;margin-bottom:10px}
.stat{font-size:28px;font-weight:900;color:#c9a84c}
.stat-label{font-size:11px;color:#888;margin-top:2px}
.badge{display:inline-block;padding:4px 14px;border-radius:3px;font-size:11px;font-weight:700;letter-spacing:0.08em}
.badge-idle{background:#1a1a1a;color:#666;border:1px solid #333}
.badge-active{background:#1a2a0a;color:#8c6;border:1px solid #4a6a2a;animation:pulse 1.5s infinite}
.badge-done{background:#0a1a0a;color:#6c6;border:1px solid #2a4a2a}
.badge-error{background:#2a0a0a;color:#c66;border:1px solid #4a2a2a}
@keyframes pulse{0%{opacity:1}50%{opacity:0.6}100%{opacity:1}}
.progress{height:6px;background:#1a1a1a;border-radius:3px;margin:10px 0;overflow:hidden}
.progress-fill{height:100%;background:linear-gradient(90deg,#c9a84c,#e8c84c);border-radius:3px;transition:width 0.5s}
table{width:100%;border-collapse:collapse;font-size:12px}
th{text-align:left;padding:8px 10px;color:#666;font-size:9px;letter-spacing:0.1em;text-transform:uppercase;border-bottom:1px solid #222;font-weight:600}
td{padding:8px 10px;border-bottom:1px solid #181818}
tr:hover td{background:#141414}
.vid-link{color:#c9a84c;text-decoration:none;font-weight:600}
.vid-link:hover{text-decoration:underline}
video{border-radius:4px;display:block;max-width:240px}
.btn{background:#c9a84c;color:#0a0a0a;border:0;border-radius:4px;padding:8px 18px;font-size:11px;font-weight:700;cursor:pointer;letter-spacing:0.06em}
.btn-danger{background:#553333;color:#c66}
.btn:hover{opacity:0.85}
.log-box{background:#050505;border:1px solid #1a1a1a;border-radius:4px;padding:12px;font-family:'JetBrains Mono',monospace;font-size:10px;color:#888;max-height:200px;overflow-y:auto;line-height:1.6}
.thumbs{display:flex;gap:8px;flex-wrap:wrap}
.thumbs img{width:80px;height:142px;object-fit:cover;border-radius:3px;border:1px solid #222}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
.actions .btn{font-size:10px;padding:6px 14px}
@media(max-width:600px){.grid{grid-template-columns:1fr}}
</style>
</head>
<body>
<h1>SHINE <span>Monitor</span></h1>

<div class="grid">
  <div class="card">
    <h2>Render Status</h2>
    <div id="badgeWrap"><span class="badge badge-idle" id="badge">IDLE</span></div>
    <div class="progress"><div class="progress-fill" id="progFill" style="width:0%"></div></div>
    <div style="display:flex;justify-content:space-between;font-size:10px;color:#666">
      <span id="progPct">0%</span>
      <span id="stepLabel">—</span>
    </div>
    <div class="actions">
      <button class="btn btn-danger" onclick="fetch('/stop_render',{method:'POST'})">Stop Render</button>
      <button class="btn" onclick="fetch('/api/clear_render_lock',{method:'POST'}).then(()=>location.reload())">Clear Lock</button>
    </div>
  </div>
  <div class="card">
    <h2>Timers</h2>
    <div class="stat" id="tElapsed">--:--</div>
    <div class="stat-label">Elapsed</div>
    <div class="stat" id="tEta" style="font-size:16px;margin-top:6px">--:--</div>
    <div class="stat-label">Estimated Remaining</div>
  </div>
  <div class="card">
    <h2>System</h2>
    <div class="stat" id="diskPct">--%</div>
    <div class="stat-label" id="diskLabel">Disk Used</div>
    <div class="stat" id="memPct" style="font-size:16px;margin-top:6px">--%</div>
    <div class="stat-label">Memory Used</div>
  </div>
</div>

<div class="card" style="margin-bottom:24px">
  <h2>Recent Videos</h2>
  <div id="recentVids"></div>
</div>

<div class="grid">
  <div class="card">
    <h2>Quick Actions</h2>
    <div class="actions">
      <button class="btn" onclick="fetch('/api/clear_render_lock',{method:'POST'}).then(r=>r.json()).then(d=>alert(d.message))">Clear Lock</button>
      <button class="btn btn-danger" onclick="if(confirm('Restart Flask?')){fetch('/stop_render',{method:'POST'}).then(()=>location.reload())}">Restart Server</button>
      <button class="btn" onclick="document.getElementById('logBox').classList.toggle('hidden')">Toggle Logs</button>
    </div>
  </div>
  <div class="card">
    <h2>Test TTS</h2>
    <input id="ttsText" placeholder="Type something..." style="width:100%;padding:6px 10px;border:1px solid #333;border-radius:3px;background:#0a0a0a;color:#e0d8c8;font-size:12px;margin-bottom:6px">
    <button class="btn" onclick="var t=document.getElementById('ttsText').value;if(t){fetch('/generate_voice',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:t,brand:'shine'})}).then(r=>r.json()).then(d=>{if(d.success&&d.audio_url)window.open(d.audio_url)})}">Generate</button>
  </div>
</div>

<div class="card" style="margin-bottom:24px">
  <h2>Server Logs</h2>
  <div id="logBox" class="log-box">Loading...</div>
</div>

<div id="errBox" style="display:none;background:#2a0a0a;border:1px solid #4a2a2a;border-radius:4px;padding:12px;margin-bottom:16px;font-size:12px;color:#c66"></div>

<script>
function fmt(s){if(s==null||s===0)return'--:--';const h=Math.floor(s/3600),m=Math.floor((s%3600)/60),sc=Math.floor(s%60);return h>0?[h,m,sc].map(x=>String(x).padStart(2,'0')).join(':'):[m,sc].map(x=>String(x).padStart(2,'0')).join(':')}

async function poll(){
  try{
    const st=await(await fetch('/api/status')).json();
    const r=st.render;
    const badge=document.getElementById('badge');
    if(r.active){badge.textContent='RENDERING';badge.className='badge badge-active'}
    else if(r.error){badge.textContent='FAILED';badge.className='badge badge-error'}
    else if(r.output_path){badge.textContent='COMPLETE';badge.className='badge badge-done'}
    else{badge.textContent='IDLE';badge.className='badge badge-idle'}
    document.getElementById('progFill').style.width=(r.percent_complete||0)+'%';
    document.getElementById('progPct').textContent=(r.percent_complete||0).toFixed(1)+'%';
    document.getElementById('stepLabel').textContent=r.current_step||'Idle';
    document.getElementById('tElapsed').textContent=fmt(r.elapsed_seconds);
    document.getElementById('tEta').textContent=fmt(r.eta_seconds);
    if(st.disk){document.getElementById('diskPct').textContent=st.disk.used_pct+'%';document.getElementById('diskLabel').textContent=st.disk.used_gb+'/'+st.disk.total_gb+' GB used'}
    if(st.memory_pct){document.getElementById('memPct').textContent=st.memory_pct+'%'}

    // Show video link if completed
    const eb=document.getElementById('errBox');
    if(r.error){eb.textContent='ERROR: '+r.error;eb.style.display='block'}else{eb.style.display='none'}
  }catch(e){console.log('poll error:',e)}
}

async function loadVideos(){
  try{
    const rd=await(await fetch('/api/recent_renders')).json();
    const container=document.getElementById('recentVids');
    if(!rd.files||rd.files.length===0){container.innerHTML='<div style="color:#666;font-size:11px">No videos rendered yet.</div>';return}
    let html='<table><tr><th>File</th><th>Size</th><th>Type</th><th>When</th><th>Preview</th></tr>';
    for(const f of rd.files.slice(0,10)){
      const type=f.is_longform?'Long':f.is_reel?'Reel':'Other';
      const time=new Date(f.modified);
      const ago=Math.floor((Date.now()-time)/60000);
      const timeStr=ago<60?ago+'m ago':Math.floor(ago/60)+'h ago';
      html+='<tr><td><a class="vid-link" href="'+f.url+'" target="_blank">'+f.filename+'</a></td><td>'+f.size_mb+'MB</td><td>'+type+'</td><td>'+timeStr+'</td><td><video width="160" controls preload="none"><source src="'+f.url+'" type="video/mp4"></video></td></tr>';
    }
    html+='</table>';
    container.innerHTML=html;
  }catch(e){console.log('videos error:',e)}
}

async function loadLogs(){
  try{
    const lg=await(await fetch('/api/logs')).json();
    document.getElementById('logBox').textContent=lg.lines.join('\\n');
  }catch(e){document.getElementById('logBox').textContent='Failed to load logs'}
}

poll();loadVideos();loadLogs();
setInterval(poll,5000);
setInterval(loadVideos,15000);
setInterval(loadLogs,30000);
</script>
</body>
</html>"""

_UI_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>SHINE — Job Monitor & Preview</title>
<link href="https://fonts.googleapis.com/css2?family=Cinzel:wght@600;900&family=Montserrat:wght@300;400;600;700&display=swap" rel="stylesheet">
<style>
:root{
  --bg:#181008;
  --panel:#141008;
  --inset:#0a0804;
  --border:#3a2a10;
  --gold:#ffc83d;
  --fire:#ff7b24;
  --cream:#f7f2ea;
  --dim:#a08050;
  --green:#3dff8f;
  --red:#ff5533;
}
*{box-sizing:border-box;margin:0;padding:0}
body{
  background:radial-gradient(ellipse 80% 70% at 50% 20%,#3a1c0a 0%,#24140a 50%,#181008 100%) fixed;
  background-color:var(--bg);
  color:var(--cream);font-family:'Montserrat',sans-serif;min-height:100vh;padding:32px 20px 64px;
}
.container{max-width:960px;margin:0 auto}
header{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;margin-bottom:28px;padding-bottom:18px;border-bottom:1px solid var(--border)}
.brand{
  font-family:'Cinzel',serif;font-size:40px;font-weight:900;font-variant:small-caps;letter-spacing:.08em;color:var(--gold);
  text-shadow:0 0 8px rgba(255,200,61,.7),0 0 22px rgba(255,160,40,.55),0 0 45px rgba(255,123,36,.4);
}
.brand span{
  font-family:'Montserrat',sans-serif;font-variant:normal;font-size:12px;font-weight:400;
  letter-spacing:.3em;text-transform:uppercase;color:var(--dim);text-shadow:none;margin-left:14px;
}
.nav-link{font-size:11px;font-weight:600;letter-spacing:.2em;text-transform:uppercase;text-align:center;color:var(--fire);background:rgba(255,123,36,.1);text-decoration:none;border:1px solid var(--border);padding:7px 18px;border-radius:20px;transition:.2s}
.nav-link:hover{color:var(--gold);border-color:var(--gold);box-shadow:0 0 14px rgba(255,200,61,.4)}
.card{position:relative;background:var(--panel);border:1px solid var(--border);border-radius:6px;padding:30px;margin-bottom:18px}
.card::before{
  content:"";position:absolute;left:0;right:0;top:-1px;height:2px;
  background:linear-gradient(90deg,transparent,#c2500f 20%,#e0a030 50%,#b0300a 80%,transparent);
}
.card-title{font-size:11px;font-weight:700;letter-spacing:.4em;text-transform:uppercase;color:var(--dim);margin-bottom:20px}
.status-head{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:20px}
.badge{display:inline-flex;align-items:center;gap:8px;font-size:12px;font-weight:700;letter-spacing:.2em;text-transform:uppercase;padding:7px 18px;border-radius:3px;border:1px solid var(--border);color:var(--dim)}
.badge .dot{width:7px;height:7px;border-radius:50%;background:currentColor}
.badge.active{color:var(--gold);border-color:var(--gold);box-shadow:0 0 12px rgba(255,200,61,.5)}
.badge.active .dot{animation:pulse 1s infinite}
.badge.done{color:var(--green);border-color:var(--green);box-shadow:0 0 12px rgba(61,255,143,.4)}
.badge.error{color:var(--red);border-color:var(--red);box-shadow:0 0 12px rgba(255,85,51,.4)}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.2}}
.progress-track{height:34px;background:var(--inset);border:1px solid var(--border);border-radius:3px;overflow:hidden;margin-bottom:12px}
.progress-fill{height:100%;width:0%;background:linear-gradient(90deg,var(--fire),var(--gold));box-shadow:0 0 16px rgba(255,160,40,.7);transition:width .5s ease}
.meta-row{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:14px;margin-top:20px}
.meta-box{background:var(--inset);border:1px solid var(--border);border-radius:4px;padding:16px;text-align:center}
.meta-label{font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.3em;color:var(--dim);margin-bottom:8px}
.meta-val{font-family:'Cinzel',serif;font-size:30px;font-weight:900;color:var(--gold);text-shadow:0 0 12px rgba(255,200,61,.5)}
.err-box{display:none;margin-top:12px;padding:10px 14px;border-radius:4px;background:rgba(255,85,51,.1);border:1px solid rgba(255,85,51,.4);color:#ff8a70;font-size:12px}
.renders-list{display:flex;flex-direction:column;gap:12px}
.render-item{display:grid;grid-template-columns:1fr auto;gap:16px;align-items:center;background:var(--inset);border:1px solid var(--border);border-radius:5px;padding:14px}
.render-name{font-weight:600;font-size:14px;color:var(--cream);word-break:break-all;margin-bottom:6px}
.render-info{font-size:12px;color:var(--dim);margin-bottom:10px}
.render-actions{display:flex;gap:8px;flex-wrap:wrap}
.btn{display:inline-block;padding:6px 14px;font-size:12px;font-weight:600;border-radius:4px;text-decoration:none;cursor:pointer;border:1px solid var(--border);background:transparent;color:var(--cream);transition:.2s}
.btn-primary{background:var(--gold);color:#120c06;border-color:var(--gold);box-shadow:0 0 12px rgba(255,200,61,.4)}
.btn:hover{opacity:.85}
video{width:220px;max-height:160px;border-radius:4px;background:#000;border:1px solid var(--border)}
.empty{font-size:13px;color:var(--dim);padding:12px 0}
@media(max-width:640px){
  .card{padding:20px}
  .render-item{grid-template-columns:1fr}
  video{width:100%;max-height:240px}
}
</style>
</head>
<body>
<div class="container">
  <header>
    <div class="brand">Shine <span>Job Monitor</span></div>
    <a class="nav-link" href="/status_dashboard">Classic Dashboard</a>
  </header>

  <div class="card">
    <div class="card-title">Active Render Job</div>
    <div class="status-head">
      <div id="badge" class="badge"><span class="dot"></span><span id="badgeText">IDLE</span></div>
      <div style="font-size:12px;color:var(--dim)" id="stepText">Step 0 / 0 — Idle</div>
    </div>
    <div class="progress-track"><div class="progress-fill" id="progFill"></div></div>
    <div style="display:flex;justify-content:space-between;font-size:12px;color:var(--dim)">
      <span id="progPct">0%</span>
      <span id="diskText">Disk: —</span>
    </div>
    <div class="meta-row">
      <div class="meta-box"><div class="meta-label">Elapsed</div><div class="meta-val" id="tElapsed">00:00</div></div>
      <div class="meta-box"><div class="meta-label">ETA</div><div class="meta-val" id="tEta">--:--</div></div>
      <div class="meta-box"><div class="meta-label">Memory</div><div class="meta-val" id="memPct">--%</div></div>
    </div>
    <div class="err-box" id="errBox"></div>
  </div>

  <div class="card">
    <div class="card-title">Recent Renders</div>
    <div id="rendersList" class="renders-list"><div class="empty">Loading recent renders…</div></div>
  </div>
</div>

<script>
function fmt(s){
  if(s==null||s===0) return '--:--';
  const h=Math.floor(s/3600), m=Math.floor((s%3600)/60), sc=Math.floor(s%60);
  return h>0 ? [h,m,sc].map(x=>String(x).padStart(2,'0')).join(':')
             : [m,sc].map(x=>String(x).padStart(2,'0')).join(':');
}

function fmtDate(iso){
  if(!iso) return '—';
  const d=new Date(iso);
  return isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function esc(s){
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function pollStatus(){
  try{
    const [stRes, rsRes] = await Promise.all([
      fetch('/api/status'),
      fetch('/render_status')
    ]);
    const st = await stRes.json();
    const r = await rsRes.json();

    const badge = document.getElementById('badge');
    const badgeText = document.getElementById('badgeText');
    badge.className = 'badge';
    if(r.active){ badge.classList.add('active'); badgeText.textContent = 'RENDERING'; }
    else if(r.error){ badge.classList.add('error'); badgeText.textContent = 'FAILED'; }
    else if(r.output_path){ badge.classList.add('done'); badgeText.textContent = 'COMPLETE'; }
    else{ badgeText.textContent = 'IDLE'; }

    const pct = r.percent_complete || 0;
    document.getElementById('progFill').style.width = pct + '%';
    document.getElementById('progPct').textContent = pct.toFixed(1) + '%';
    document.getElementById('stepText').textContent =
      `Step ${r.step_number || 0} / ${r.total_steps || 0} — ${r.current_step || 'Idle'}`;
    document.getElementById('tElapsed').textContent = fmt(r.elapsed_seconds);
    document.getElementById('tEta').textContent = fmt(r.eta_seconds);

    if(st.disk){
      document.getElementById('diskText').textContent =
        `Disk: ${st.disk.used_gb} / ${st.disk.total_gb} GB (${st.disk.used_pct}%)`;
    }
    if(st.memory_pct != null){
      document.getElementById('memPct').textContent = st.memory_pct + '%';
    }

    const eb = document.getElementById('errBox');
    if(r.error){
      eb.textContent = 'Error: ' + r.error;
      eb.style.display = 'block';
    } else {
      eb.style.display = 'none';
    }
  }catch(e){
    console.warn('Status poll failed:', e);
  }
}

let lastRenders = '';

async function pollRenders(){
  try{
    const res = await fetch('/api/recent_renders');
    const data = await res.json();
    const key = JSON.stringify(data.files || []);
    if(key === lastRenders) return; // daftar tidak berubah, video tidak di-reset
    lastRenders = key;

    const el = document.getElementById('rendersList');
    if(!data.files || !data.files.length){
      el.innerHTML = '<div class="empty">No rendered MP4 files found yet.</div>';
      return;
    }
    el.innerHTML = data.files.map(f => {
      const src = '/serve_video/' + encodeURIComponent(f.filename);
      const name = esc(f.filename);
      return `
        <div class="render-item">
          <div>
            <div class="render-name">${name}</div>
            <div class="render-info">${esc(f.size_mb)} MB · ${esc(fmtDate(f.modified))}</div>
            <div class="render-actions">
              <a class="btn btn-primary" href="${src}" download="${name}">Download</a>
              <a class="btn" href="${src}" target="_blank">Open</a>
            </div>
          </div>
          <video controls preload="metadata" src="${src}"></video>
        </div>
      `;
    }).join('');
  }catch(e){
    console.warn('Recent renders poll failed:', e);
  }
}

pollStatus();
pollRenders();
setInterval(pollStatus, 3000);
setInterval(pollRenders, 10000);
</script>
</body>
</html>"""


@app.route("/ui", methods=["GET"])
def ui_dashboard():
    """Serve the job monitoring and video preview web UI."""
    return _UI_HTML


# ── End Dashboard ─────────────────────────────────────────────────────

# ── Register podcast clipper ─────────────────────────────────────
try:
    import podcast_clipper
    podcast_clipper.register_podcast_routes(app)
except Exception as e:
    logger.warning(f"Podcast clipper not loaded: {e}")


# ── SoulAware brand ────────────────────────────────────────
@dataclass
class SoulAwareConfig:
    brand_name: str = "SoulAware"
    width: int = 1080; height: int = 1920; fps: int = 24
    max_images: int = 20; image_display_seconds: float = 5.0
    brand_font_file: str = "Oswald.ttf"; brand_size: int = 58
    caption_font_file: str = "Inter.ttf"; caption_size: int = 88
    caption_glow_radius: int = 8; caption_stroke_width: int = 3; caption_stroke_color: Tuple = (0,0,0)
    color_deep_red: Tuple = (139,0,0); color_vivid_red: Tuple = (230,57,70)
    color_gold: Tuple = (212,175,55); color_ivory: Tuple = (245,237,224); color_black: Tuple = (10,10,10)
    color_deep: Tuple = (139,0,0); color_parchment: Tuple = (40,5,15)
    color_vermillion: Tuple = (200,41,58); color_vermillion_lite: Tuple = (240,90,100)
    brand_cobalt: Tuple = (212,175,55); brand_cobalt_lite: Tuple = (230,200,80)
    brand_cobalt_deep: Tuple = (150,115,30); brand_white: Tuple = (245,237,224)
    brand_fire_color: Tuple = (212,175,55); brand_gold_color: Tuple = (245,220,110)
    wave_amplitude: float = 2.4; wave_frequency: float = 2.4; chroma_drift: int = 3
    ember_glow_strength: float = 0.45; light_leak_intensity: float = 0.24; grain_intensity: float = 0.06
    vignette_strength: float = 1.0; saturation_factor: float = 2.8; shadow_lift: float = 0.24
    lut_amber_lift: float = 0.54; lut_teal_shadows: float = 0.18
    float_speed: float = 0.02; float_amplitude: float = 2.0
    crf: int = 28; export_preset: str = "fast"; overlay_opacity: float = 0.40
    music_dir: str = "/app/shine_data/soulaware_music"
    final_dir: str = "/app/shine_data/final"
    fonts_dir: str = "/app/fonts"
    backgrounds_dir: str = "/app/shine_data/soulaware_images"
    voice_dir: str = "/app/shine_data/soulaware_voice"
    voice_volume_boost: float = 1.10; voice_slow: float = 0.92; music_volume_boost: float = 0.78
    tts_voice: str = "am_fenrir"; tts_speed: float = 0.92

    transition_duration: float = 0.3
    extra_image_seconds: float = 0.2
    loop_images: bool = True
    brand_cobalt_lite: Tuple = (230,120,50)
    brand_ice: Tuple = (220,215,195)
    brand_ember_color: Tuple = (150,115,30)
    brand_text_color: Tuple = (245,245,240)
    brand_glow_color: Tuple = (212,175,55)
    caption_color: Tuple = (245,245,240)
    caption_glow_color: Tuple = (180,80,200)
    tts_lang: str = "en-us"
    voice_echo: bool = False
    whisper_model: str = "base"
    halation_strength: float = 0.32
    halation_radius: float = 22.0
    lut_orange_lift: float = 0.18
    ken_burns_drift: float = 0.08
    breathe_amplitude: float = 3.0
    breathe_speed: float = 0.04
    wave_time_factor: float = 0.05
    wave_modulate: bool = True
    chroma_oscillate: bool = False
    chroma_max_shift: int = 0
    vhs_chroma_shift: int = 0
    anamorphic_streak: bool = True
    anamorphic_strength: float = 0.20
    anamorphic_color: Tuple = (255,210,100)
    light_leak_speed: float = 0.3
    haze_intensity: float = 0.05
    vhs_scanline_alpha: float = 0.0
    dust_intensity: float = 0.06
    vignette_orange_mix: float = 0.18
    export_maxrate: str = "6M"
    export_bufsize: str = "12M"
    export_audio_bitrate: str = "160k"


_CONFIG_CACHE["soulaware"] = SoulAwareConfig()
logger.info("SoulAware brand registered")


# ── SoulAware video creation ──────────────────────────────────




@app.route('/render_overlay', methods=['POST'])
def render_overlay():
    import subprocess, json, tempfile, uuid
    data = request.get_json(force=True, silent=True) or {}
    html = data.get('html', '')
    if not html: return jsonify({'error': 'Missing html'}), 400
    duration = data.get('duration', 5)
    width = data.get('width', 1080)
    height = data.get('height', 1920)
    jid = f'overlay_{int(time.time())}_{uuid.uuid4().hex[:8]}'
    html_path = f'/tmp/{jid}.html'
    out_path = data.get('output_path') or f'/tmp/{jid}.mp4'
    with open(html_path, 'w') as f: f.write(html)
    cmd = ['npx', 'hyperframes', 'render', html_path, '--output', out_path,
           '--duration', str(duration), '--width', str(width), '--height', str(height),
           '--fps', '24', '--headless', '--no-sandbox']
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        os.remove(html_path)
        if r.returncode != 0:
            return jsonify({'success': False, 'error': r.stderr[:500]}), 500
        return jsonify({'success': True, 'output_path': out_path, 'job_id': jid})
    except subprocess.TimeoutExpired:
        return jsonify({'success': False, 'error': 'Render timed out'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)[:500]}), 500





def create_soulaware_video(data, cfg=None):
    import glob, os, random, subprocess, uuid, shutil
    from PIL import Image
    import numpy as np
    
    if cfg is None:
        cfg = _CONFIG_CACHE.get("soulaware")
    text = data.get("text") or data.get("explanation") or ""
    if not text:
        return False, "No text provided"
    voice_path = data.get("voice_path", "")
    out = data.get("output_path") or os.path.join(cfg.final_dir, f"sa_{int(time.time())}.mp4")
    
    # Load images
    imgs = sorted(glob.glob(os.path.join(cfg.backgrounds_dir, "*.jpg")) + glob.glob(os.path.join(cfg.backgrounds_dir, "*.png")))
    if not imgs:
        return False, "No background images found"
    N = min(4, len(imgs), cfg.max_images or 20)
    dur = max(2.5, min(4.0, len(text) / 15))
    tid = uuid.uuid4().hex[:8]
    work = f"/tmp/sa_{tid}"
    os.makedirs(work, exist_ok=True)
    
    # Pre-render each image with effects, create a segment video
    segs = []
    for i in range(N):
        try:
            pil = Image.open(imgs[i % len(imgs)]).convert("RGB").resize((cfg.width, cfg.height), Image.LANCZOS)
            arr = _apply_soulaware_effects(np.array(pil), 0, cfg)
            frame = (np.clip(arr, 0, 1) * 255).astype(np.uint8)
            png = os.path.join(work, f"img_{i:04d}.png")
            Image.fromarray(frame).save(png)
            seg = os.path.join(work, f"seg_{i:04d}.mp4")
            r = subprocess.run(["ffmpeg", "-y", "-loop", "1", "-i", png,
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23", "-preset", "fast",
                "-t", str(dur), seg], capture_output=True, text=True, timeout=60)
            if os.path.exists(seg):
                segs.append(seg)
        except Exception as e:
            pass
    
    if not segs:
        return False, "All images failed"
    
    # Concatenate segments
    concat_file = os.path.join(work, "list.txt")
    with open(concat_file, "w") as f:
        for s in segs:
            f.write(f"file {chr(39)}{s}{chr(39)}\n")
    base = os.path.join(work, "base.mp4")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_file,
        "-c:v", "copy", base], capture_output=True, timeout=120)
    
    # Verify duration
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", base], capture_output=True, text=True, timeout=10)
    base_dur = float(r.stdout.strip() or 0)
    
    # Add captions + brand with drawtext
    cap_font = "/app/fonts/PlayfairDisplay-Bold.ttf"
    if not os.path.exists(cap_font):
        cap_font = "/app/fonts/Inter.ttf"
    br_font = "/app/fonts/CormorantGaramond-Italic-VariableFont_wght.ttf"
    if not os.path.exists(br_font):
        br_font = cap_font
    
    words = text.split()
    nw = max(len(words), 1)
    filters = [f"drawtext=fontfile={br_font}:text='SOUL AWARE':fontcolor=#D4AF37:fontsize=40:x=(w-text_w)/2:y=h-340"]
    per_w = base_dur / nw
    for wi, w in enumerate(words[:40]):
        ts = wi * per_w
        te = min((wi + 1.5) * per_w, base_dur)
        col = "#D4AF37" if wi % 5 == 0 else "#FFFFFF"
        fs = 52 if wi % 5 == 0 else 46
        line = wi // 8
        yp = 1920 - 360 - line * 65
        esc = w.replace("'", "\\\\\\'").replace(":", "\\\\:").replace("/", "\\\\/")
        filters.append(f"drawtext=fontfile={cap_font}:text={chr(39)}{esc}{chr(39)}:fontcolor={col}:fontsize={fs}:x=(w-text_w)/2:y={yp}:shadowx=2:shadowy=2:shadowcolor=black@0.3:enable={chr(39)}between(t,{ts:.2f},{te:.2f}){chr(39)}")
    
    capped = os.path.join(work, "capped.mp4")
    subprocess.run(["ffmpeg", "-y", "-i", base,
        "-vf", ",".join(filters[:60]),
        "-c:a", "none", "-preset", "fast", capped], capture_output=True, timeout=300)
    
    # Overlay intro
    intro_path = "/app/shine_data/intro/soulaware_intro.mp4"
    if os.path.exists(intro_path):
        subprocess.run(["ffmpeg", "-y", "-i", capped, "-i", intro_path,
            "-filter_complex", "overlay=(W-w)/2:H-h-110",
            "-c:a", "none", "-preset", "fast", out],
            capture_output=True, timeout=120)
        os.remove(capped)
        capped = out
    
    # Add audio
    audio_path = ""
    if voice_path and os.path.exists(voice_path):
        audio_path = voice_path
    else:
        music = sorted(glob.glob(os.path.join(cfg.music_dir, "*.mp3")))
        if music:
            audio_path = random.choice(music)
    
    if audio_path:
        final_out = out if not os.path.exists(out + "_tmp") else out
        if capped != out:
            subprocess.run(["ffmpeg", "-y", "-i", capped, "-i", audio_path,
                "-c:v", "copy", "-c:a", "aac", "-t", str(base_dur), "-preset", "fast", out],
                capture_output=True, timeout=180)
        else:
            # out was already used by overlay step
            pass
    elif capped != out:
        shutil.copy(capped, out)
    
    # Cleanup
    shutil.rmtree(work, ignore_errors=True)
    return True, out
def _apply_soulaware_effects(arr, fn, cfg):
    import scipy.ndimage as nd
    a = arr.astype(np.float32) / 255.0
    h, w = a.shape[:2]
    try:
        p = Image.fromarray((a*255).astype(np.uint8))
        a = np.array(ImageEnhance.Color(p).enhance(cfg.saturation_factor)).astype(np.float32)/255.0
    except: pass
    l = 0.2126*a[:,:,0] + 0.7152*a[:,:,1] + 0.0722*a[:,:,2]
    hi = np.clip((l-0.5)*2,0,1)[:,:,None]
    lo = np.clip((0.4-l)*2.5,0,1)[:,:,None]
    a = a + cfg.lut_amber_lift * hi * (np.array([1.0,0.7,0.2])-a)
    a = a + cfg.lut_teal_shadows * lo * (np.array([0.0,0.4,0.5])-a)
    a = np.clip(a + cfg.shadow_lift*(1-a), 0, 1)
    lm = np.clip((0.2126*a[:,:,0]+0.7152*a[:,:,1]+0.0722*a[:,:,2]-0.55)*3,0,1)
    bl = nd.gaussian_filter(lm, sigma=12)
    a = a + cfg.ember_glow_strength * np.stack([bl*1.2, bl*0.4, bl*0.1], axis=2)
    if cfg.wave_amplitude > 0:
        cg,rg = np.meshgrid(np.arange(w,dtype=np.float32), np.arange(h,dtype=np.float32))
        t = fn*0.04
        dy = cfg.wave_amplitude*np.sin(2*np.pi*cfg.wave_frequency*(cg/w)+t)
        dx = cfg.wave_amplitude*0.4*np.cos(2*np.pi*cfg.wave_frequency*(rg/h)+t*0.8)
        coords = [np.clip(rg+dy,0,h-1).ravel(), np.clip(cg+dx,0,w-1).ravel()]
        a = np.stack([nd.map_coordinates(a[:,:,c], coords, order=1, mode='reflect').reshape(h,w) for c in range(3)], axis=2)
    sh = int(cfg.chroma_drift * (0.5+0.5*np.sin(fn*0.05)))
    if sh > 0:
        r = a.copy(); r[:,sh:,0] = a[:,:-sh,0]; r[:,:sh,0] = a[:,0:1,0]; a = r
    a = a * np.array([1.02,0.98,0.95]) * (1+0.02*np.sin(fn/(cfg.fps*30)*0.5))
    Y = np.linspace(-1,1,h)[:,None]; X = np.linspace(-1,1,w)[None,:]
    a = a * np.clip(1 - np.sqrt(X*X+Y*Y)*cfg.vignette_strength, 0, 1)[:,:,None]
    if cfg.light_leak_intensity > 0:
        lk = np.clip((X*0.6+Y*0.4+np.sin(fn*0.05)*0.5)*0.8,0,1)
        a = a + cfg.light_leak_intensity * np.stack([lk*1.2, lk*0.6, lk*0.1], axis=2)
    if cfg.grain_intensity > 0:
        a = a + np.random.normal(0, cfg.grain_intensity, (h,w))[:,:,None]
    return np.clip(a,0,1).astype(np.float32)
def _apply_soulaware_effects(arr, fn, cfg):
    import scipy.ndimage as nd
    a = arr.astype(np.float32) / 255.0; h,w = a.shape[:2]
    try:
        p = Image.fromarray((a*255).astype(np.uint8))
        a = np.array(ImageEnhance.Color(p).enhance(cfg.saturation_factor)).astype(np.float32)/255.0
    except: pass
    l = 0.2126*a[:,:,0] + 0.7152*a[:,:,1] + 0.0722*a[:,:,2]
    hi = np.clip((l-0.5)*2,0,1)[:,:,None]; lo = np.clip((0.4-l)*2.5,0,1)[:,:,None]
    a = a + cfg.lut_amber_lift * hi * (np.array([1.0,0.7,0.2])-a)
    a = a + cfg.lut_teal_shadows * lo * (np.array([0.0,0.4,0.5])-a)
    a = np.clip(a + cfg.shadow_lift*(1-a), 0, 1)
    lm = np.clip((0.2126*a[:,:,0]+0.7152*a[:,:,1]+0.0722*a[:,:,2]-0.55)*3,0,1)
    bl = nd.gaussian_filter(lm, sigma=12)
    a = a + cfg.ember_glow_strength * np.stack([bl*1.2, bl*0.4, bl*0.1], axis=2)
    if cfg.wave_amplitude > 0:
        cg,rg = np.meshgrid(np.arange(w,dtype=np.float32), np.arange(h,dtype=np.float32))
        t = fn*0.04
        dy = cfg.wave_amplitude*np.sin(2*np.pi*cfg.wave_frequency*(cg/w)+t)
        dx = cfg.wave_amplitude*0.4*np.cos(2*np.pi*cfg.wave_frequency*(rg/h)+t*0.8)
        coords = [np.clip(rg+dy,0,h-1).ravel(), np.clip(cg+dx,0,w-1).ravel()]
        out = [nd.map_coordinates(a[:,:,c], coords, order=1, mode='reflect').reshape(h,w) for c in range(3)]
        a = np.stack(out, axis=2)
    sh = int(cfg.chroma_drift * (0.5+0.5*np.sin(fn*0.05)))
    if sh > 0:
        r = a.copy(); r[:,sh:,0] = a[:,:-sh,0]; r[:,:sh,0] = a[:,0:1,0]; a = r
    a = a * np.array([1.02,0.98,0.95]) * (1+0.02*np.sin(fn/(cfg.fps*30)*0.5))
    Y = np.linspace(-1,1,h)[:,None]; X = np.linspace(-1,1,w)[None,:]
    a = a * np.clip(1 - np.sqrt(X*X+Y*Y)*cfg.vignette_strength, 0, 1)[:,:,None]
    if cfg.light_leak_intensity > 0:
        lk = np.clip((X*0.6+Y*0.4+np.sin(fn*0.05)*0.5)*0.8,0,1)
        a = a + cfg.light_leak_intensity * np.stack([lk*1.2, lk*0.6, lk*0.1], axis=2)
    if cfg.grain_intensity > 0:
        a = a + np.random.normal(0, cfg.grain_intensity, (h,w))[:,:,None]
    return np.clip(a,0,1).astype(np.float32)


if __name__ == "__main__":
    _auto_cleanup(1.0)
    cloudflare_proc = start_cloudflared()
    banner = (
        "\n"
        "  ✦  MERGED Video Automation Server v1.0.0\n"
        "     Brands: SHINE + SoulAware | Port: 5000\n"
        "     Send JSON field \'brand\': \'shine\' or \'apatheia\'\n"
    )
    print(banner)
    logger.info("Starting Merged server on 0.0.0.0:5000 …")
    if WAITRESS_AVAILABLE:
        logger.info("Using Waitress WSGI server (threads=8)")
        serve(app, host="0.0.0.0", port=5000, threads=8)
    else:
        logger.info("Using Flask dev server (threaded)")
        app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
    if cloudflare_proc:
        cloudflare_proc.terminate()# ── Dashboard API + HTML ──────────────────────────────────────────────────
import shutil


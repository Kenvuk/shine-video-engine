#!/usr/bin/env python3
"""SHINE Shorts renderer — production module.

The V8 look, driven by production's own voice track and Whisper word timings:
  * wordmark: orange halation "S" + cream script "hine" (Montez)
  * 2.0 s intro as a SEPARATE segment on black, before any footage
  * signature sting: swell -> drop chirp -> 58 Hz sub -> 784/1175 Hz two-tone
  * footage: full 16:9 frame, rounded corners, near-black matte, corner bug
  * captions: inside the picture, centred, Caveat-Bold, Whisper-timed

Imported by k.py, not runnable on its own.
"""
import math
import os
import re
import random
import subprocess
import sys
import tempfile
import time
import wave

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

sys.path.insert(0, "/app")
from shine.cinematic_engine.clip_composition import apply_effects_to_frame, PACK_REGISTRY  # noqa: E402
from shine.cinematic_engine.crt_screen import render_crt                              # noqa: E402

W, H, FPS = 1080, 1920, 30
CLIP_W, CLIP_CY, RADIUS = 1080, 900, 34
# generated (no stock footage) background plate fills this window height
PROC_H = 940
PROC_SCALE = float(os.environ.get("SHINE_PROC_SCALE", "0.4"))
# intro frames held before the clips; 0 = cut straight in (current direction)
INTRO_FRAMES = int(os.environ.get("SHINE_INTRO_FRAMES", "0"))
# poster frames prepended so platforms pick a designed frame, not the black intro
POSTER_FRAMES = int(os.environ.get("SHINE_POSTER_FRAMES", "3"))
STING_ON = os.environ.get("SHINE_STING", "0") == "1"
COVER_FRAMES = int(os.environ.get("SHINE_COVER_FRAMES", "3"))
VOICE_DELAY = 0.20
ORANGE = (196, 73, 0)
ORANGE_HOT = (255, 132, 46)
CREAM = (250, 246, 238)


# ── identity ────────────────────────────────────────────────────────────────
def _brand(word, size, font_path):
    f = ImageFont.truetype(font_path, size)
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    bb = probe.textbbox((0, 0), word, font=f)
    pad = 110
    w, h = bb[2] - bb[0] + pad * 2, bb[3] - bb[1] + pad * 2

    def draw(cs, cr):
        img = Image.new("RGB", (w, h), (0, 0, 0))
        d = ImageDraw.Draw(img)
        x0, y0 = pad - bb[0], pad - bb[1]
        d.text((x0, y0), "S", font=f, fill=cs)
        adv = d.textlength("S", font=f)
        d.text((x0 + adv * 0.94, y0), "hine", font=f, fill=cr)
        return img

    base = draw(ORANGE_HOT, CREAM)
    s_only = draw(ORANGE, (0, 0, 0))
    s_hot = draw((255, 214, 170), (0, 0, 0))
    out = np.asarray(base, np.float32)
    for radius, gain, tint in ((96, 0.85, (255, 84, 12)), (52, 1.15, (255, 96, 20)),
                               (26, 1.25, (255, 122, 44)), (11, 1.05, (255, 168, 92)),
                               (4, 0.85, (255, 220, 176))):
        blur = np.asarray(s_only.filter(ImageFilter.GaussianBlur(radius)), np.float32)
        out = out + blur * (np.array(tint, np.float32) / 255.0) * gain
    out = out + np.asarray(s_hot.filter(ImageFilter.GaussianBlur(2.2)), np.float32) * 0.55

    img = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    arr = np.asarray(img).max(2)
    ys, xs = np.where(arr > 12)
    if len(xs):
        img = img.crop((max(0, xs.min() - 24), max(0, ys.min() - 24),
                        min(img.width, xs.max() + 24), min(img.height, ys.max() + 24)))
    return img


def _matte():
    yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    base = np.repeat((6 + 10 * (1 - np.abs(yy - 0.5) * 2))[:, :, None], W, axis=1)
    return np.repeat(base, 3, axis=2).clip(0, 255).astype(np.uint8)


def _rounded(img_rgb, radius=RADIUS):
    h, w = img_rgb.shape[:2]
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    m = np.asarray(mask, np.float32)[..., None] / 255.0
    return (img_rgb.astype(np.float32) * m).astype(np.uint8), m


def _paste(canvas, logo, x, y):
    lw, lh = logo.size
    reg = canvas[y:y + lh, x:x + lw].astype(np.float32)
    canvas[y:y + lh, x:x + lw] = np.clip(reg + np.asarray(logo, np.float32), 0, 255).astype(np.uint8)
    return canvas


# ── intro ───────────────────────────────────────────────────────────────────
def _sweep():
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    x = xx + (yy - H / 2) * 0.18
    band = np.clip(1.0 - np.abs(x - W / 2) / 260.0, 0, 1) ** 2.4
    streak = np.clip(1.0 - np.abs(x - W / 2) / 3.0, 0, 1) ** 2
    return (band[..., None] * np.array([255, 236, 210], np.float32) + streak[..., None] * 255.0)


def _shift(arr, dx):
    h, w = arr.shape[:2]
    if dx == 0:
        return arr
    out = np.zeros_like(arr)
    if dx > 0:
        out[:, dx:] = arr[:, :w - dx]
    else:
        out[:, :w + dx] = arr[:, -dx:]
    return out


def _intro_frames(logo):
    lw, lh = logo.size
    sweep = _sweep()
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    r = np.sqrt(((xx - W / 2) / (W * 0.55)) ** 2 + ((yy - H / 2) / (H * 0.30)) ** 2)
    pulse = (np.clip(1 - r, 0, 1) ** 3)[..., None] * np.array(ORANGE_HOT, np.float32)
    rng = np.random.default_rng(11)
    embers = [(int(rng.integers(0, W)), 0.9 + 0.6 * (i % 5) / 5) for i in range(14)]

    frames = []
    for i in range(INTRO_FRAMES):
        c = np.zeros((H, W, 3), np.float32)
        if i >= 2:
            k = 0.92 + 0.08 * min(1.0, (i - 2) / 6.0)
            lg = logo.resize((max(1, int(lw * k)), max(1, int(lh * k))), Image.LANCZOS)
            arr = np.asarray(lg, np.float32)
            x, y = (W - lg.width) // 2, (H - lg.height) // 2
            c[y:y + lg.height, x:x + lg.width] += arr
            if i < 7:
                tr = _shift(np.asarray(logo, np.float32), 6 * (7 - i))[:lg.height, :lg.width]
                c[y:y + lg.height, x:x + lg.width] += tr * 0.18 * (1 - (i - 2) / 5.0)
        if 3 <= i <= 9:
            t = (i - 3) / 6.0
            c += _shift(sweep, int(-W * 0.75 + t * W * 1.5)) * (1.0 - abs(t - 0.5) * 1.4) * 0.55
        if 2 <= i <= 10:
            c += pulse * (max(0.0, 1.0 - (i - 2) / 8.0) * 0.55)
        if i >= 4:
            for (ex, sp) in embers:
                prog = ((i - 4) / 56.0) * sp
                ey = int(H * 0.62 - prog * H * 0.35)
                if 0 <= ey < H:
                    y0, y1 = max(0, ey - 6), min(H, ey + 7)
                    x0, x1 = max(0, ex - 6), min(W, ex + 7)
                    gy, gx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
                    d = np.sqrt((gx - ex) ** 2 + (gy - ey) ** 2)
                    c[y0:y1, x0:x1] += (np.clip(1 - d / 5.0, 0, 1)[..., None] ** 2) * \
                        np.array(ORANGE_HOT, np.float32) * (0.35 * (1 - prog))
        if i >= 52:
            c *= max(0.0, 1.0 - (i - 52) / 7.0)
        frames.append(np.clip(c, 0, 255).astype(np.uint8))
    return frames


def _sting(path, sr=48000, total=None):
    total = total or max(1.8, INTRO_FRAMES / float(FPS))
    n = int(sr * total)
    mix = np.zeros(n, np.float32)
    rng = np.random.default_rng(9)

    def add(sig, t0, gain=1.0):
        i0 = int(t0 * sr)
        seg = min(len(sig), n - i0)
        if seg > 0:
            mix[i0:i0 + seg] += sig[:seg] * gain

    sl = int(0.16 * sr)
    add((rng.standard_normal(sl) * np.linspace(0, 1, sl) ** 2.2).astype(np.float32), 0.0, 0.22)

    dl = int(0.12 * sr)
    tt = np.arange(dl) / sr
    f = 1900 * np.exp(-tt / 0.032) + 380
    add((np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-tt / 0.022) * 0.9).astype(np.float32), 0.10)

    bl = int(0.60 * sr)
    tt = np.arange(bl) / sr
    add((np.sin(2 * np.pi * 58 * tt) * np.exp(-tt / 0.17) * 0.95).astype(np.float32), 0.105)

    def bell(freq, dur=0.9, amp=0.4):
        t = np.arange(int(dur * sr)) / sr
        s = (np.sin(2 * np.pi * freq * t) * np.exp(-t / 0.28) +
             0.45 * np.sin(2 * np.pi * freq * 2.01 * t) * np.exp(-t / 0.14) +
             0.22 * np.sin(2 * np.pi * freq * 3.02 * t) * np.exp(-t / 0.08))
        return (s * np.clip(t / 0.004, 0, 1) * amp).astype(np.float32)

    add(bell(784.0, amp=0.42), 0.22)
    add(bell(1174.7, amp=0.34), 0.34)

    tl = int(0.6 * sr)
    add((rng.standard_normal(tl) * np.exp(-np.arange(tl) / (0.12 * sr)) * 0.06).astype(np.float32), 0.36)

    peak = float(np.abs(mix).max()) or 1.0
    mix *= 10 ** (-2.0 / 20) / peak
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((np.clip(mix, -1, 1) * 32767).astype(np.int16).tobytes())
    return path


# ── captions ────────────────────────────────────────────────────────────────
def _cues(words, offset, group=3):
    cues = []
    for i in range(0, len(words), group):
        g = words[i:i + group]
        cues.append([" ".join(w["text"] for w in g), float(g[0]["start"]) + offset,
                     float(g[-1]["end"]) + offset])
    for i in range(len(cues) - 1):
        cues[i][2] = max(cues[i][2], cues[i + 1][1] - 0.02)
    return cues


def _draw_caption(canvas, text, y0, ch, font, alpha=1.0,
                  accent=(230, 120, 50), cream=(255, 252, 245)):
    """Mileast captions: fade in, and the sentence-final word in orange with halation."""
    base = Image.fromarray(canvas).convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    max_w = int(W * 0.82)
    lines, cur = [], ""
    for w_ in text.split():
        trial = (cur + " " + w_).strip()
        if d.textlength(trial, font=font) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = w_
    if cur:
        lines.append(cur)

    ends_sentence = bool(re.search(r"[.!?]\s*$", text.strip()))
    lh = int(font.size * 1.22)
    y = y0 + int(ch * 0.58) - (lh * len(lines)) // 2

    for li, ln in enumerate(lines):
        words = ln.split(" ")
        total = d.textlength(ln, font=font)
        x = (W - total) / 2
        last_line = li == len(lines) - 1

        for wi, wd in enumerate(words):
            is_accent = last_line and ends_sentence and wi == len(words) - 1
            if is_accent:
                # halation: the word bled, blurred, and laid UNDER the crisp type
                glow = Image.new("RGBA", base.size, (0, 0, 0, 0))
                gd = ImageDraw.Draw(glow)
                gd.text((x, y), wd, font=font, fill=accent + (255,),
                        stroke_width=10, stroke_fill=accent + (255,))
                glow = glow.filter(ImageFilter.GaussianBlur(18))
                wide = glow.filter(ImageFilter.GaussianBlur(42))
                layer = Image.alpha_composite(layer, wide)
                layer = Image.alpha_composite(layer, glow)
                d = ImageDraw.Draw(layer)

            fill = (accent + (255,)) if is_accent else (cream + (255,))
            d.text((x, y), wd, font=font, fill=fill,
                   stroke_width=5, stroke_fill=(8, 6, 5, 255))
            x += d.textlength(wd + " ", font=font)
        y += lh

    if alpha < 1.0:
        a = layer.split()[3].point(lambda v: int(v * max(0.0, min(1.0, alpha))))
        layer.putalpha(a)

    out = Image.alpha_composite(base, layer).convert("RGB")
    return np.asarray(out)


def _audio_duration(path):
    """ffprobe first: production sometimes writes MP3 data under a .wav name,
    which libsndfile refuses. ffmpeg reads it regardless of extension."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=nw=1:nk=1", path],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        if out:
            return float(out)
    except Exception:
        pass
    try:
        import soundfile as sf
        i = sf.info(path)
        return i.frames / i.samplerate
    except Exception:
        return 30.0


# ── procedural background ───────────────────────────────────────────────────
def _procedural_plate(script, duration, cfg=None, seed=0, style=None, log=print):
    """Render a silent script-driven motion plate sized for the clip window.

    Deterministic per script/seed; cached under shine_data/cache/procedural-backgrounds.
    Returns (path, info). Raises on failure so the caller can decide to fall back.
    """
    from background_engine import BackgroundEngine, STYLE_NAMES
    base_dir = getattr(cfg, "base_dir", None) or "/app/shine_data"
    cache_dir = os.path.join(base_dir, "cache", "procedural-backgrounds")
    style_norm = (style or "").strip().lower() or None
    if style_norm and style_norm not in STYLE_NAMES:
        log("shorts: unknown procedural_style=%r; router picks style" % style)
        style_norm = None
    engine = BackgroundEngine(
        width=CLIP_W, height=PROC_H, fps=FPS, seed=int(seed or 0),
        render_scale=PROC_SCALE, cache_dir=cache_dir,
        cache_max_bytes=512 * 1024 * 1024, cache_max_age_days=7,
    )
    out = tempfile.mktemp(suffix=".mp4")
    result = engine.render_mp4(script, float(duration), out, style=style_norm,
                               preset="ultrafast", crf=22, use_cache=True, overwrite=True)
    info = {"path": out, "styles": [s.style for s in result.plan.scenes],
            "cache_hit": result.cache_hit, "render_seconds": result.render_seconds}
    log("shorts: procedural plate styles=%s cache_hit=%s render=%.1fs"
        % (info["styles"], info["cache_hit"], info["render_seconds"]))
    return out, info


# ── main entry ──────────────────────────────────────────────────────────────
def prepend_cover(video_path, cover_png, frames=None, fps=None, log=print):
    """Hold the exact cover image for the first frames, then the video.

    Done after the render so the frame-0 poster and the sidecar cover are the
    same pixels — platforms that take a frame cannot pick a different design.
    """
    import subprocess
    frames = max(1, COVER_FRAMES if frames is None else frames)
    fps = FPS if fps is None else fps
    dur = frames / float(fps)
    tmp = video_path.replace(".mp4", "_poster.mp4")
    try:
        vid_dur = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video_path],
            capture_output=True, text=True).stdout.strip() or 0)
    except Exception:
        vid_dur = 0.0
    bound = dur + (vid_dur if vid_dur > 0 else 60.0)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-loop", "1", "-framerate", str(fps), "-t", "%.4f" % dur, "-i", cover_png,
        "-f", "lavfi", "-t", "%.4f" % dur, "-i", "anullsrc=r=48000:cl=stereo",
        "-i", video_path,
        "-filter_complex",
        "[0:v]scale=1080:1920,setsar=1,fps=%d[p];"
        "[2:v]scale=1080:1920,setsar=1,fps=%d[v];"
        "[p][v]concat=n=2:v=1:a=0[vv];"
        "[1:a][2:a]concat=n=2:v=0:a=1[aa]" % (fps, fps),
        "-map", "[vv]", "-map", "[aa]",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-t", "%.3f" % bound, tmp,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) < 50000:
        log("shorts: cover prepend failed (%s)" % (r.stderr or "").strip()[-200:])
        return False
    os.replace(tmp, video_path)
    log("shorts: cover prepended for %.2fs -> %s" % (dur, os.path.basename(video_path)))
    return True


def render_shorts(voice_wav, words, cfg, out_path, pack_name="cinematic",
                  clips_dir=None, seconds=None, log=print, script="",
                  background_mode="auto", procedural_style=None, seed=0):
    """Render the vertical Short. Returns (ok, path_or_error).

    background_mode: "auto" (clips if present, else procedural plate),
    "procedural" (always generated), "clips"/"legacy"/"images" (stock clips only).
    seed=0 picks a fresh random seed per render so every video gets its own art;
    pass an explicit seed to reproduce a look.
    """
    t_start = time.monotonic()
    if not seed:
        seed = (int(time.time() * 1000) ^ (os.getpid() << 8)) & 0x7FFFFFFF
        log("shorts: generative seed=%d (fresh per render)" % seed)
    _base = getattr(cfg, "base_dir", "/app/shine_data")
    fonts = getattr(cfg, "fonts_dir", None) or os.path.join(_base, "fonts")
    clips_dir = clips_dir or getattr(cfg, "clips_dir", None) or os.path.join(_base, "clips", "raw")
    music_dir = getattr(cfg, "music_dir", None) or os.path.join(_base, "music")

    audio_dur = _audio_duration(voice_wav)
    shift = POSTER_FRAMES / float(FPS)          # poster card in front of the intro
    total = (seconds or max(30.0, INTRO_FRAMES / FPS + VOICE_DELAY + audio_dur + 1.0)) + shift
    total_frames = int(total * FPS)
    voice_start = shift + INTRO_FRAMES / FPS + VOICE_DELAY

    pack = PACK_REGISTRY.get(pack_name) or PACK_REGISTRY["cinematic"]
    logo_big = _brand("Shine", 190, os.path.join(fonts, "Montez.ttf"))
    logo_small = _brand("Shine", 60, os.path.join(fonts, "Montez.ttf"))
    matte = _matte()
    intro = _intro_frames(logo_big) if INTRO_FRAMES > 0 else []

    # the cover itself, held for the first frames — same design/text as the PNG
    poster = None
    if POSTER_FRAMES > 0 and script:
        try:
            import hashlib as _hl
            from thumb_gen_editorial import render as _cover_render
            seed_hash = int(_hl.sha256(script.encode()).hexdigest()[:8], 16)
            pimg, pmeta = _cover_render(script, seed=seed_hash)
            poster = np.asarray(pimg.convert("RGB"))
            log("shorts: poster design=%s for first %d frames" % (pmeta["design"], POSTER_FRAMES))
        except Exception as exc:
            log("shorts: poster skipped (%s)" % exc)

    cap_font = ImageFont.truetype(os.path.join(fonts, "Mileast.otf"), 58)
    cues = _cues(words, voice_start) if words else []

    pool = sorted(f for f in os.listdir(clips_dir) if f.lower().endswith((".mp4", ".mov", ".webm"))) if os.path.isdir(clips_dir) else []
    bg_mode = str(background_mode or "auto").strip().lower()
    if bg_mode not in ("auto", "procedural", "clips", "legacy", "images"):
        log("shorts: unknown background_mode=%r; using auto" % background_mode)
        bg_mode = "auto"
    use_proc = bg_mode == "procedural" or (bg_mode == "auto" and not pool)
    plate_path = None
    if use_proc:
        plate_text = script or " ".join(w.get("text", "") for w in (words or [])).strip() or "shine"
        try:
            plate_path, plate_info = _procedural_plate(plate_text, total, cfg=cfg,
                                                       seed=seed, style=procedural_style, log=log)
        except Exception as exc:
            log("shorts: procedural plate failed (%s)" % exc)
            if not pool:
                return False, "procedural background failed: %s" % exc
            use_proc = False
    if not use_proc and not pool:
        return False, "no clips in %s" % clips_dir
    rng = random.Random(int(time.time()))
    rng.shuffle(pool)
    seg_frames = int(2.5 * FPS)
    n_clips = max(1, math.ceil((total_frames - POSTER_FRAMES - INTRO_FRAMES) / seg_frames))

    def _compose(bgr, frame_no):
        fh, fw = bgr.shape[:2]
        ch = max(430, min(940, int(round(CLIP_W * fh / fw))))
        if (fw, fh) == (CLIP_W, ch):
            small = bgr
        else:
            small = cv2.resize(bgr, (CLIP_W, ch), interpolation=cv2.INTER_AREA)
        pil = Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
        rgb_clip = np.asarray(render_crt(pil, CLIP_W, ch, "c").convert("RGB"))
        try:
            eff = apply_effects_to_frame(rgb_clip[:, :, ::-1].copy(), pack, 0, 0, 7,
                                         type("C", (), {"effect_boost": 1.0})())
            if eff is not None and eff.shape[:2] == (ch, CLIP_W):
                rgb_clip = np.clip(eff, 0, 255).astype(np.uint8)[:, :, ::-1]
        except Exception:
            pass
        rgb_clip, mask = _rounded(rgb_clip)
        canvas = matte.copy()
        y0 = CLIP_CY - ch // 2
        region = canvas[y0:y0 + ch].astype(np.float32)
        canvas[y0:y0 + ch] = (region * (1 - mask) + rgb_clip.astype(np.float32) * mask).astype(np.uint8)
        canvas = _paste(canvas, logo_small, 34, y0 + 26)

        if cues:
            ts = frame_no / FPS
            for txt, s, e in cues:
                if s <= ts < e:
                    _fade = 0.22
                    _a = 1.0 if _fade <= 0 else min(1.0, max(0.0, (ts - s) / _fade))
                    canvas = _draw_caption(canvas, txt, y0, ch, cap_font, alpha=_a)
                    break
        return canvas

    tmp_video = tempfile.mktemp(suffix=".mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (W, H), "-r", str(FPS), "-i", "-", "-an",
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p", tmp_video]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    n = 0
    if poster is not None:
        for _ in range(POSTER_FRAMES):
            if n >= total_frames:
                break
            proc.stdin.write(np.ascontiguousarray(poster).tobytes()); n += 1

    for f in intro:
        if n >= total_frames:
            break
        proc.stdin.write(np.ascontiguousarray(f).tobytes()); n += 1

    if use_proc:
        # one continuous generated plate: read it straight through, never loop segments
        cap = cv2.VideoCapture(plate_path)
        while n < total_frames:
            ok, bgr = cap.read()
            if not ok:
                log("shorts: procedural plate ended early at frame %d/%d" % (n, total_frames))
                break
            proc.stdin.write(np.ascontiguousarray(_compose(bgr, n)).tobytes())
            n += 1
        cap.release()
    else:
        for k in range(n_clips):
            if n >= total_frames:
                break
            cap = cv2.VideoCapture(os.path.join(clips_dir, pool[k % len(pool)]))
            want, got = min(seg_frames, total_frames - n), 0
            while got < want:
                ok, bgr = cap.read()
                if not ok:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    ok, bgr = cap.read()
                    if not ok:
                        break
                proc.stdin.write(np.ascontiguousarray(_compose(bgr, n)).tobytes())
                n += 1; got += 1
            cap.release()
    proc.stdin.close(); proc.wait()
    if proc.returncode != 0:
        return False, "video encode failed"

    sting = _sting(tempfile.mktemp(suffix=".wav"), total=max(1.8, INTRO_FRAMES / float(FPS))) if STING_ON else None
    music = None
    if os.path.isdir(music_dir):
        tracks = sorted(f for f in os.listdir(music_dir) if f.lower().endswith((".mp3", ".wav", ".m4a")))
        if tracks:
            music = os.path.join(music_dir, rng.choice(tracks))

    mix = tempfile.mktemp(suffix=".wav")
    inputs = ["-i", tmp_video]
    parts, labels = [], []
    nxt = 1
    if sting:
        inputs += ["-i", sting]
        ms = int(shift * 1000)
        parts.append("[%d:a]adelay=%d|%d,aformat=sample_rates=48000:channel_layouts=stereo[imp]" % (nxt, ms, ms))
        labels.append("[imp]")
        nxt += 1
    inputs += ["-i", voice_wav]
    vs = int(voice_start * 1000)
    parts.append("[%d:a]adelay=%d|%d,aformat=sample_rates=48000:channel_layouts=stereo[vo]" % (nxt, vs, vs))
    labels.insert(0, "[vo]")
    nxt += 1
    if music:
        inputs += ["-stream_loop", "-1", "-i", music]
        parts.append("[%d:a]volume=0.07,afade=t=out:st=%.2f:d=1.4,"
                     "aformat=sample_rates=48000:channel_layouts=stereo[mu]"
                     % (nxt, max(0.2, total - 1.4)))
        labels.append("[mu]")
        nxt += 1
    fc = ";".join(parts) + ";" + "".join(labels) + \
         "amix=inputs=%d:duration=longest:dropout_transition=0[a]" % len(labels)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", fc,
                    "-map", "[a]", "-t", "%.3f" % total, "-ar", "48000", "-ac", "2", mix], check=False)

    def ebur(p, what="I"):
        import re
        err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", p,
                              "-af", "ebur128=peak=true", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        key = r"^\s*I:\s*(-?\d+\.\d+)\s*LUFS" if what == "I" else r"^\s*Peak:\s*(-?\d+\.\d+)\s*dBFS"
        m = re.findall(key, err, re.M)
        return float(m[-1]) if m else None

    gain = -14.0 - (ebur(mix) or -25.0)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    for _ in range(3):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mix, "-i", tmp_video,
                        "-filter_complex", "[0:a]volume=%.2fdB,alimiter=limit=0.7:level=disabled[a]" % gain,
                        "-map", "1:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        "-ar", "48000", "-t", "%.3f" % total, "-movflags", "+faststart", out_path],
                       check=False)
        tp = ebur(out_path, "TP")
        if tp is None or tp <= -1.0:
            break
        gain -= (tp + 1.3)

    log("SHORTS done frames=%d %.1fs total=%.2f I=%.1f TP=%.1f out=%s"
        % (n, time.monotonic() - t_start, total, ebur(out_path) or 0, ebur(out_path, "TP") or 0, out_path))
    for p in (tmp_video, sting, mix, plate_path):
        if not p:
            continue
        try:
            os.remove(p)
        except OSError:
            pass
    return True, out_path

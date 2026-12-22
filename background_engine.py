"""Deterministic, script-aware procedural motion backgrounds for SHINE.

The module writes silent H.264 MP4 background plates. K.py remains the
orchestrator and can place the resulting plate below its existing audio,
captions, typography, and export stages. No network/API calls are made.

Example:
    engine = BackgroundEngine(width=1080, height=1920, fps=30, seed=17)
    result = engine.render_mp4(
        "Fear makes a small uncertainty feel enormous. With patience, it softens.",
        duration=12.0,
        output_path="/tmp/shine-procedural.mp4",
    )
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

import cv2
import numpy as np

ENGINE_VERSION = "0.4.2"
STYLE_NAMES = (
    "liquid_gradients",
    "floating_particles",
    "geometric_structures",
    "volumetric_fog",
    "abstract_waveforms",
    "digital_grids",
    "fluid_distortions",
    "glowing_orbs",
    "energy_fields",
    "atmospheric_light_rays",
    "organic_flowing_shapes",
    "cinematic_abstract_environments",
    "neon_fiber_flow",
    "neon_marbling",
    "neon_splash_paint",
    "neon_pop_mosaic",
    "generative",
)
STYLE_LABELS = {
    "liquid_gradients": "Iridescent liquid glass",
    "floating_particles": "Floating particles",
    "geometric_structures": "Geometric structures",
    "volumetric_fog": "Volumetric fog",
    "abstract_waveforms": "Abstract waveforms",
    "digital_grids": "Digital grids",
    "fluid_distortions": "Fluid distortions",
    "glowing_orbs": "Glowing orbs",
    "energy_fields": "Energy fields",
    "atmospheric_light_rays": "Atmospheric light rays",
    "organic_flowing_shapes": "Organic flowing shapes",
    "cinematic_abstract_environments": "Cinematic abstract environments",
    "neon_fiber_flow": "Neon fiber light trails",
    "neon_marbling": "Neon fluid marbling",
    "neon_splash_paint": "Neon paint splash",
    "neon_pop_mosaic": "Neon pop mosaic",
    "generative": "Unique generative art",
}


@dataclass(frozen=True)
class Palette:
    name: str
    deep: tuple[int, int, int]
    mid: tuple[int, int, int]
    light: tuple[int, int, int]
    accent: tuple[int, int, int]
    secondary: tuple[int, int, int]


PALETTES: dict[str, Palette] = {
    "calm": Palette("calm", (8, 17, 35), (18, 55, 78), (89, 145, 157), (95, 213, 202), (128, 124, 207)),
    "love": Palette("love", (28, 11, 35), (70, 26, 58), (153, 81, 87), (246, 173, 128), (212, 116, 176)),
    "fear": Palette("fear", (6, 11, 23), (26, 30, 54), (66, 73, 105), (103, 174, 202), (139, 96, 185)),
    "grief": Palette("grief", (10, 17, 33), (29, 43, 66), (87, 105, 131), (129, 178, 191), (115, 121, 173)),
    "hope": Palette("hope", (12, 22, 35), (39, 61, 65), (153, 151, 116), (242, 197, 117), (118, 194, 167)),
    "anger": Palette("anger", (19, 8, 18), (62, 20, 29), (132, 48, 38), (238, 107, 57), (194, 65, 99)),
    "wonder": Palette("wonder", (9, 12, 34), (28, 33, 79), (91, 92, 151), (127, 202, 239), (190, 124, 214)),
    "neutral": Palette("neutral", (12, 17, 29), (34, 44, 60), (91, 105, 120), (166, 188, 197), (116, 132, 165)),
}

EMOTION_TERMS: dict[str, set[str]] = {
    "calm": {"calm", "quiet", "breathe", "peace", "still", "soften", "gentle", "rest", "slow", "safe"},
    "love": {"love", "heart", "together", "connection", "intimacy", "trust", "beloved", "care", "partner"},
    "fear": {"fear", "anxiety", "panic", "worry", "threat", "danger", "dangerous", "unsafe", "afraid", "terrified", "uncertain", "doubt", "stress", "overwhelm"},
    "grief": {"grief", "loss", "gone", "miss", "mourning", "empty", "hurt", "pain", "lonely", "goodbye"},
    "hope": {"hope", "healing", "future", "grow", "change", "become", "courage", "possible", "light", "rise"},
    "anger": {"anger", "rage", "betrayal", "unfair", "fight", "resent", "blame", "furious", "revolt"},
    "wonder": {"universe", "mystery", "wonder", "infinite", "stars", "meaning", "cosmos", "dream", "imagine"},
}
SUBJECT_TERMS: dict[str, set[str]] = {
    "relationships": {"love", "heart", "partner", "relationship", "attachment", "connection", "trust", "breakup", "intimacy", "together"},
    "anxiety": {"anxiety", "fear", "panic", "worry", "stress", "nervous", "uncertain", "overthink", "threat"},
    "growth": {"grow", "growth", "healing", "change", "future", "become", "courage", "habit", "potential", "overcome"},
    "memory": {"memory", "remember", "past", "childhood", "dream", "time", "forget", "story", "experience"},
    "loss": {"grief", "loss", "gone", "miss", "mourning", "goodbye", "empty", "lonely", "absence"},
    "mind": {"mind", "brain", "thought", "psychology", "emotion", "belief", "attention", "identity", "consciousness"},
    "science": {"science", "neural", "chemical", "research", "signal", "system", "data", "pattern", "physics"},
    "spirituality": {"soul", "spirit", "meaning", "faith", "universe", "wonder", "purpose", "infinite", "sacred"},
    "nature": {"ocean", "water", "forest", "wind", "earth", "rain", "mountain", "river", "nature", "sky"},
}
STYLE_BY_SUBJECT: dict[str, tuple[str, ...]] = {
    "relationships": ("neon_marbling", "neon_fiber_flow", "neon_splash_paint", "glowing_orbs"),
    "anxiety": ("neon_fiber_flow", "neon_splash_paint", "energy_fields", "digital_grids"),
    "growth": ("neon_marbling", "neon_fiber_flow", "atmospheric_light_rays", "organic_flowing_shapes"),
    "memory": ("neon_splash_paint", "neon_marbling", "fluid_distortions", "liquid_gradients"),
    "loss": ("neon_fiber_flow", "neon_marbling", "volumetric_fog", "atmospheric_light_rays"),
    "mind": ("neon_marbling", "neon_pop_mosaic", "neon_fiber_flow", "geometric_structures"),
    "science": ("neon_fiber_flow", "neon_pop_mosaic", "digital_grids", "energy_fields"),
    "spirituality": ("neon_fiber_flow", "neon_marbling", "atmospheric_light_rays", "cinematic_abstract_environments"),
    "nature": ("neon_marbling", "neon_fiber_flow", "liquid_gradients", "volumetric_fog"),
    "general": STYLE_NAMES,
}
STYLE_BY_EMOTION: dict[str, tuple[str, ...]] = {
    "calm": ("neon_fiber_flow", "neon_marbling", "liquid_gradients", "volumetric_fog"),
    "love": ("neon_marbling", "neon_splash_paint", "neon_fiber_flow", "glowing_orbs"),
    "fear": ("neon_fiber_flow", "neon_splash_paint", "energy_fields", "volumetric_fog"),
    "grief": ("neon_fiber_flow", "neon_marbling", "volumetric_fog", "fluid_distortions"),
    "hope": ("neon_marbling", "neon_pop_mosaic", "neon_fiber_flow", "atmospheric_light_rays"),
    "anger": ("neon_splash_paint", "neon_fiber_flow", "energy_fields", "fluid_distortions"),
    "wonder": ("neon_marbling", "neon_fiber_flow", "neon_pop_mosaic", "cinematic_abstract_environments"),
    "neutral": STYLE_NAMES,
}

# ── designer neon themes ────────────────────────────────────────────────────
# Each theme owns a dark base + ink, bright neon strokes, and a cyclic LUT ramp
# (dark stops in the ramp create the marbled depth bands).
NEON_THEME_NAMES = ("ultraviolet", "acid_pop", "plasma_sunset", "toxic_cyber", "sunset_chrome", "emerald_berry")
NEON_THEMES: dict[str, dict] = {
    "ultraviolet": {
        "base": (5, 6, 26), "ink": (8, 5, 44), "light": (235, 245, 255),
        "neon": ((0, 229, 255), (56, 130, 255), (124, 58, 237), (219, 39, 119), (255, 79, 216), (255, 255, 255)),
        "lut": ((6, 4, 30), (20, 10, 78), (72, 20, 170), (124, 58, 237), (0, 190, 255), (0, 235, 255), (255, 46, 214), (255, 170, 250), (60, 30, 120)),
    },
    "acid_pop": {
        "base": (12, 3, 24), "ink": (26, 5, 44), "light": (255, 255, 255),
        "neon": ((255, 46, 136), (255, 106, 0), (255, 214, 10), (34, 255, 136), (0, 225, 255), (140, 92, 255), (255, 255, 255)),
        "lut": ((14, 3, 30), (255, 46, 136), (255, 106, 0), (255, 214, 10), (34, 255, 136), (0, 225, 255), (140, 92, 255), (255, 46, 136)),
    },
    "plasma_sunset": {
        "base": (9, 2, 16), "ink": (28, 5, 34), "light": (255, 250, 235),
        "neon": ((255, 58, 92), (255, 130, 30), (255, 220, 80), (0, 235, 200), (40, 120, 255), (255, 120, 255)),
        "lut": ((10, 2, 18), (120, 10, 80), (255, 58, 92), (255, 130, 30), (255, 220, 80), (0, 235, 200), (40, 120, 255), (160, 60, 255), (30, 6, 40)),
    },
    "toxic_cyber": {
        "base": (2, 9, 16), "ink": (4, 22, 30), "light": (240, 255, 250),
        "neon": ((0, 255, 190), (160, 255, 40), (255, 240, 60), (255, 70, 170), (0, 160, 255), (230, 255, 255)),
        "lut": ((3, 12, 20), (0, 90, 100), (0, 255, 190), (160, 255, 40), (255, 240, 60), (255, 70, 170), (0, 160, 255), (10, 40, 60)),
    },
    "sunset_chrome": {
        "base": (16, 6, 24), "ink": (40, 12, 40), "light": (255, 248, 240),
        "neon": ((255, 94, 140), (255, 150, 60), (255, 225, 150), (120, 200, 255), (190, 120, 255), (255, 255, 255)),
        "lut": ((20, 8, 30), (140, 30, 90), (255, 94, 140), (255, 150, 60), (255, 225, 150), (120, 200, 255), (190, 120, 255), (50, 18, 60)),
    },
    "emerald_berry": {
        "base": (3, 12, 18), "ink": (6, 30, 36), "light": (240, 255, 248),
        "neon": ((0, 255, 170), (60, 255, 110), (0, 210, 255), (255, 60, 180), (190, 90, 255), (255, 240, 120)),
        "lut": ((4, 14, 22), (0, 120, 110), (0, 255, 170), (60, 255, 110), (0, 210, 255), (255, 60, 180), (190, 90, 255), (20, 40, 60)),
    },
}


def _neon_theme(seed: int, salt: str) -> tuple[str, dict]:
    name = NEON_THEME_NAMES[_stable_int("neon-theme", salt, seed) % len(NEON_THEME_NAMES)]
    return name, NEON_THEMES[name]


def _theme_lut(theme: dict, n: int = 1024) -> np.ndarray:
    stops = np.asarray(theme["lut"], np.float32)
    m = len(stops)
    pos = np.linspace(0.0, m, n, endpoint=False)
    i0 = np.floor(pos).astype(np.int32) % m
    i1 = (i0 + 1) % m
    f = (pos - np.floor(pos)).astype(np.float32)[:, None]
    f = f * f * (3.0 - 2.0 * f)
    return stops[i0] * (1.0 - f) + stops[i1] * f
STOP_WORDS = set("""a an the and or but if then than when while as because so to of in on at by for from with about into over under through after before is are was were be been being do does did can could should would may might will this that these those it its they them their we our you your i me my he she his her who what which where why how not no yes very just more most less only also than too all any each every some such own same feel feels feeling make makes made get gets got seem seems become becomes one two three new learn possible""".split())


@dataclass(frozen=True)
class ScenePlan:
    index: int
    text: str
    start: float
    duration: float
    subject: str
    emotion: str
    keywords: tuple[str, ...]
    intensity: float
    palette: str
    style: str
    seed: int
    plan_seed: int = 0

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass(frozen=True)
class BackgroundPlan:
    text: str
    duration: float
    width: int
    height: int
    fps: int
    seed: int
    scenes: tuple[ScenePlan, ...]
    caption_safe_zone: tuple[float, float] = (0.60, 0.95)
    transition_seconds: float = 0.65

    def to_dict(self) -> dict:
        return {
            "engine_version": ENGINE_VERSION,
            "duration": self.duration,
            "resolution": [self.width, self.height],
            "fps": self.fps,
            "seed": self.seed,
            "caption_safe_zone": list(self.caption_safe_zone),
            "transition_seconds": self.transition_seconds,
            "scenes": [asdict(s) | {"end": s.end} for s in self.scenes],
        }


@dataclass(frozen=True)
class RenderResult:
    output_path: str
    frames: int
    duration: float
    width: int
    height: int
    fps: int
    render_seconds: float
    cache_hit: bool
    plan: BackgroundPlan

    @property
    def realtime_factor(self) -> float:
        return self.render_seconds / max(self.duration, 1e-6)


def _stable_int(*parts: object) -> int:
    raw = "\x1f".join(str(p) for p in parts).encode("utf-8", "replace")
    return int.from_bytes(hashlib.sha256(raw).digest()[:4], "big")


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z'-]{1,}", (text or "").lower())


def _keywords(text: str, limit: int = 6) -> tuple[str, ...]:
    words = [w.strip("'-") for w in _words(text)]
    meaningful = [w for w in words if w not in STOP_WORDS and len(w) > 2]
    return tuple(w for w, _ in Counter(meaningful).most_common(limit))


def _emotion(text: str) -> str:
    tokens = set(_words(text))
    strong = {"panic", "danger", "dangerous", "terrified", "afraid", "rage", "grief", "betrayal", "healing", "hope"}
    scores = {name: sum(3 if word in strong else 1 for word in tokens & terms) for name, terms in EMOTION_TERMS.items()}
    best = max(scores, key=scores.get) if scores else "neutral"
    return best if scores.get(best, 0) else "neutral"


def _subject(text: str) -> str:
    tokens = set(_words(text))
    scores = {name: len(tokens & terms) for name, terms in SUBJECT_TERMS.items()}
    best = max(scores, key=scores.get) if scores else "general"
    return best if scores.get(best, 0) else "general"


def _intensity(text: str, emotion: str) -> float:
    tokens = set(_words(text))
    hot = {"panic", "scream", "urgent", "fight", "rage", "terrified", "crisis", "shatter", "explode", "never"}
    soft = {"quiet", "gentle", "breathe", "slow", "soft", "still", "rest", "peace"}
    value = 0.34 + 0.085 * len(tokens & hot) - 0.045 * len(tokens & soft)
    value += min(0.14, (text.count("!") + text.count("?") * 0.4) * 0.035)
    if emotion in ("anger", "fear"):
        value += 0.16
    elif emotion in ("calm", "grief"):
        value -= 0.08
    return float(np.clip(value, 0.18, 0.95))


def _split_script(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if not text:
        return ["A quiet moment becomes a new beginning."]
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\s+[;:]\s+", text) if p.strip()]
    expanded: list[str] = []
    for part in parts:
        if len(_words(part)) > 24:
            clauses = [p.strip() for p in re.split(r"\s+(?:but|however|yet|then|although|while)\s+", part, flags=re.I) if p.strip()]
            expanded.extend(clauses if len(clauses) > 1 else [part])
        else:
            expanded.append(part)
    return expanded or [text]


def _choose_style(subject: str, emotion: str, sentence: str, index: int, seed: int, previous: str | None, forced: str | None) -> str:
    if forced is not None:
        if forced not in STYLE_NAMES:
            raise ValueError(f"unknown style {forced!r}; choose one of {STYLE_NAMES}")
        return forced
    # Default: every scene gets its own freshly synthesised generative artwork
    # (unique palette + composition recipe per scene seed). The named styles
    # remain available by forcing `style=` explicitly.
    return "generative"


def build_plan(
    text: str,
    duration: float,
    *,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    seed: int = 0,
    style: str | None = None,
    max_scenes: int = 7,
    min_scene_seconds: float = 1.4,
    max_scene_seconds: float = 5.0,
    transition_seconds: float = 0.65,
) -> BackgroundPlan:
    """Analyze narration locally and create a deterministic scene/style plan."""
    if duration <= 0:
        raise ValueError("duration must be positive")
    if width < 64 or height < 64 or fps < 1 or fps > 60:
        raise ValueError("resolution must be >=64x64 and fps must be 1..60")
    if width % 2 or height % 2:
        raise ValueError("H.264 yuv420p output requires even width and height")
    sentences = _split_script(text)
    if len(sentences) > max_scenes:
        # Merge adjacent sentences with the same detected topic first, then
        # concatenate the shortest neighboring pair until the cap is met.
        while len(sentences) > max_scenes:
            scores = []
            for i in range(len(sentences) - 1):
                same = _subject(sentences[i]) == _subject(sentences[i + 1])
                scores.append((0 if same else 1, len(_words(sentences[i])) + len(_words(sentences[i + 1])), i))
            _, _, ix = min(scores)
            sentences[ix:ix + 2] = [sentences[ix] + " " + sentences[ix + 1]]
    if duration < len(sentences) * min_scene_seconds:
        while len(sentences) > 1 and duration < len(sentences) * min_scene_seconds:
            ix = min(range(len(sentences) - 1), key=lambda i: len(_words(sentences[i])) + len(_words(sentences[i + 1])))
            sentences[ix:ix + 2] = [sentences[ix] + " " + sentences[ix + 1]]

    summaries = []
    for i, sentence in enumerate(sentences):
        emotion = _emotion(sentence)
        subject = _subject(sentence)
        summaries.append({
            "text": sentence,
            "emotion": emotion,
            "subject": subject,
            "keywords": _keywords(sentence),
            "intensity": _intensity(sentence, emotion),
        })

    # Split long scenes so no single generated artwork runs longer than
    # max_scene_seconds (roughly one short clip). Split parts get their own
    # scene seed, so each part draws its own unique artwork and crossfades in.
    weights = [max(1, len(_words(sm["text"]))) ** 0.72 for sm in summaries]
    # raw durations include the crossfade overlap (timeline_span > duration), so
    # split against the on-screen budget minus one transition to keep every
    # rendered artwork at <= max_scene_seconds.
    _t_est = min(max(0.0, float(transition_seconds)), duration * 0.12)
    _split_budget = max(1.0, float(max_scene_seconds) - _t_est) if max_scene_seconds else 0.0
    rough = [duration * w / sum(weights) for w in weights] if weights else []
    if max_scene_seconds and max_scene_seconds > 0 and summaries:
        split_summaries = []
        for i, sm in enumerate(summaries):
            w_i = weights[i]
            parts = int(math.ceil(rough[i] / _split_budget)) if rough[i] > _split_budget * 1.02 else 1
            parts = max(1, parts)
            for j in range(parts):
                part = dict(sm)
                if j > 0:
                    part["_split"] = True
                part["_weight"] = w_i / parts
                split_summaries.append(part)
        summaries = split_summaries

    selected_styles=[]
    previous_style=None
    for i,summary in enumerate(summaries):
        chosen=_choose_style(summary["subject"],summary["emotion"],summary["text"],i,seed,previous_style,style)
        selected_styles.append(chosen)
        previous_style=chosen
    transitions=[]
    for i in range(len(summaries)-1):
        changes = (selected_styles[i] != selected_styles[i+1]
                   or summaries[i]["emotion"] != summaries[i+1]["emotion"]
                   or summaries[i]["subject"] != summaries[i+1]["subject"]
                   or bool(summaries[i+1].get("_split")))
        if changes:
            transitions.append(min(max(0.0,float(transition_seconds)),duration*.12))
        else:
            transitions.append(0.0)
    timeline_span=duration+sum(transitions)
    weights = [float(sm.get("_weight", max(1, len(_words(sm["text"]))) ** 0.72)) for sm in summaries]
    raw = [timeline_span * w / sum(weights) for w in weights]
    # Enforce a useful minimum scene length while preserving the exact total.
    for _ in range(3):
        short = [i for i, d in enumerate(raw) if d < min_scene_seconds]
        if not short or len(raw) == 1:
            break
        for i in short:
            deficit = min_scene_seconds - raw[i]
            donors = [j for j in range(len(raw)) if j != i and raw[j] > min_scene_seconds]
            if donors:
                j = max(donors, key=lambda k: raw[k])
                raw[j] -= deficit
                raw[i] += deficit
    correction = timeline_span - sum(raw)
    raw[-1] += correction

    scenes: list[ScenePlan] = []
    start = 0.0
    for i, (summary, scene_duration) in enumerate(zip(summaries, raw)):
        scene_seed = _stable_int(seed, i, summary["text"])
        selected_style = selected_styles[i]
        palette = summary["emotion"] if summary["emotion"] in PALETTES else "neutral"
        scenes.append(ScenePlan(
            index=i,
            text=summary["text"],
            start=start,
            duration=float(scene_duration),
            subject=summary["subject"],
            emotion=summary["emotion"],
            keywords=summary["keywords"],
            intensity=summary["intensity"],
            palette=palette,
            style=selected_style,
            seed=scene_seed,
            plan_seed=int(seed),
        ))
        if i < len(transitions):
            start += scene_duration-transitions[i]
        else:
            start += scene_duration
    return BackgroundPlan(text=text, duration=float(duration), width=width, height=height, fps=fps, seed=int(seed), scenes=tuple(scenes), transition_seconds=max(0.0,float(transition_seconds)))


class BackgroundEngine:
    """Stream deterministic RGB frames to FFmpeg; memory stays frame-bounded."""

    def __init__(
        self,
        *,
        width: int = 1080,
        height: int = 1920,
        fps: int = 30,
        seed: int = 0,
        render_scale: float = 0.55,
        caption_safe_zone: tuple[float, float] = (0.60, 0.95),
        cache_dir: str | Path | None = None,
        cache_max_bytes: int = 512 * 1024 * 1024,
        cache_max_age_days: int = 7,
        transition_seconds: float = 0.65,
    ) -> None:
        if width < 64 or height < 64 or width % 2 or height % 2:
            raise ValueError("width and height must be even integers >=64")
        if not 1 <= fps <= 60:
            raise ValueError("fps must be 1..60")
        if not 0.25 <= render_scale <= 1.0:
            raise ValueError("render_scale must be between 0.25 and 1.0")
        a, b = caption_safe_zone
        if not (0 <= a < b <= 1):
            raise ValueError("caption_safe_zone must be normalized start/end values")
        self.width, self.height, self.fps = int(width), int(height), int(fps)
        self.seed = int(seed)
        self.render_scale = float(render_scale)
        self.safe_zone = (float(a), float(b))
        self.cache_dir = Path(cache_dir).expanduser() if cache_dir else None
        self.cache_max_bytes = int(cache_max_bytes)
        self.cache_max_age_days = int(cache_max_age_days)
        self.transition_seconds = max(0.0, float(transition_seconds))
        self.work_w = max(160, int(round(width * render_scale / 2) * 2))
        self.work_h = max(160, int(round(height * render_scale / 2) * 2))
        yy, xx = np.mgrid[0:self.work_h, 0:self.work_w].astype(np.float32)
        self._x = xx
        self._y = yy
        self._u = xx / max(1, self.work_w - 1)
        self._v = yy / max(1, self.work_h - 1)
        self._xn = self._u * 2.0 - 1.0
        self._yn = self._v * 2.0 - 1.0
        self._particle_cache: dict[tuple[int, int], tuple] = {}
        self._geometry_cache: dict[tuple[int, int], tuple] = {}

    def plan(self, text: str, duration: float, *, style: str | None = None) -> BackgroundPlan:
        return build_plan(text, duration, width=self.width, height=self.height, fps=self.fps, seed=self.seed, style=style, transition_seconds=self.transition_seconds)

    def frame_at(self, plan: BackgroundPlan, t: float) -> np.ndarray:
        """Render one full-resolution RGB frame at absolute time t."""
        t = float(np.clip(t, 0.0, max(0.0, plan.duration - 1.0 / plan.fps)))
        idx = len(plan.scenes) - 1
        for i, scene in enumerate(plan.scenes):
            if t < scene.end or i == len(plan.scenes) - 1:
                idx = i
                break
        scene = plan.scenes[idx]
        local_t = max(0.0, t - scene.start)
        current = self._render_scene(scene, local_t)
        if idx < len(plan.scenes) - 1:
            next_scene = plan.scenes[idx + 1]
            trans = min(plan.transition_seconds, scene.duration * 0.28, next_scene.duration * 0.28)
            trans_start = scene.end - trans
            if trans > 0 and t >= trans_start:
                amount = float(np.clip((t - trans_start) / trans, 0.0, 1.0))
                amount = amount * amount * (3.0 - 2.0 * amount)
                incoming = self._render_scene(next_scene, max(0.0, t - next_scene.start))
                current = cv2.addWeighted(current, 1.0 - amount, incoming, amount, 0.0)
        current = self._caption_safe(current)
        if (self.work_w, self.work_h) != (self.width, self.height):
            current = cv2.resize(current, (self.width, self.height), interpolation=cv2.INTER_CUBIC)
        return np.ascontiguousarray(current, dtype=np.uint8)

    def render_png(self, text: str, duration: float, output_path: str | Path, *, t: float | None = None, style: str | None = None) -> BackgroundPlan:
        plan = self.plan(text, duration, style=style)
        moment = float(t if t is not None else duration * 0.52)
        frame = self.frame_at(plan, moment)
        p = Path(output_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            raise FileExistsError(f"refusing to overwrite {p}")
        if not cv2.imwrite(str(p), cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)):
            raise RuntimeError(f"could not write preview frame: {p}")
        return plan

    def render_mp4(
        self,
        text: str,
        duration: float,
        output_path: str | Path,
        *,
        style: str | None = None,
        preset: str = "ultrafast",
        crf: int = 21,
        overwrite: bool = False,
        use_cache: bool = True,
    ) -> RenderResult:
        if duration <= 0:
            raise ValueError("duration must be positive")
        plan = self.plan(text, duration, style=style)
        output = Path(output_path).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists() and not overwrite:
            raise FileExistsError(f"refusing to overwrite {output}")
        frame_count = max(1, int(math.ceil(duration * self.fps - 1e-9)))
        exact_duration = frame_count / self.fps
        cache_hit = False
        cache_path = self._cache_path(plan, preset, crf) if use_cache and self.cache_dir else None
        if cache_path and cache_path.is_file() and not overwrite:
            if self._probe_video(cache_path):
                shutil.copy2(cache_path, output)
                os.utime(cache_path, None)
                cache_hit = True
                return RenderResult(str(output), frame_count, exact_duration, self.width, self.height, self.fps, 0.0, True, plan)

        fd, temp_name = tempfile.mkstemp(prefix=f".{output.stem}.", suffix=".partial.mp4", dir=str(output.parent))
        os.close(fd)
        temp_output = Path(temp_name)
        cmd = [
            "ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s:v", f"{self.width}x{self.height}",
            "-r", str(self.fps), "-i", "pipe:0", "-an", "-t", f"{exact_duration:.6f}",
            "-c:v", "libx264", "-preset", preset, "-crf", str(int(crf)), "-threads", "1",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp_output),
        ]
        start = time.perf_counter()
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            assert proc.stdin is not None
            for i in range(frame_count):
                frame = self.frame_at(plan, i / self.fps)
                proc.stdin.write(frame.tobytes())
            proc.stdin.close()
            stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
            rc = proc.wait()
            if rc != 0 or not temp_output.is_file() or temp_output.stat().st_size < 1024:
                raise RuntimeError(f"ffmpeg background render failed (rc={rc}): {stderr[-800:]}")
            if not self._probe_video(temp_output):
                raise RuntimeError("ffprobe rejected generated background video")
            if output.exists() and overwrite:
                output.unlink()
            os.replace(temp_output, output)
        except BaseException:
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass
            raise
        finally:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.stderr:
                    proc.stderr.close()
            except Exception:
                pass
            temp_output.unlink(missing_ok=True)
        elapsed = time.perf_counter() - start
        if cache_path and output.is_file():
            self._store_cache(output, cache_path)
            self._prune_cache()
        return RenderResult(str(output), frame_count, exact_duration, self.width, self.height, self.fps, elapsed, cache_hit, plan)

    def _render_scene(self, scene: ScenePlan, t: float) -> np.ndarray:
        method = getattr(self, f"_style_{scene.style}", None)
        if method is None:
            raise ValueError(f"style renderer missing: {scene.style}")
        frame = method(scene, max(0.0, float(t)))
        if frame.shape[:2] != (self.work_h, self.work_w):
            raise RuntimeError(f"{scene.style} returned {frame.shape}, expected {(self.work_h, self.work_w, 3)}")
        return frame

    def _base(self, scene: ScenePlan, t: float, *, drift: float = 1.0) -> np.ndarray:
        p = PALETTES.get(scene.palette, PALETTES["neutral"])
        y = self._v
        wave = 0.045 * np.sin(self._xn * 2.0 + t * 0.15 * drift + scene.seed % 7)
        mix = np.clip(0.13 + 0.38 * y + wave, 0.0, 0.8)[..., None]
        dark = np.asarray(p.deep, dtype=np.float32)
        mid = np.asarray(p.mid, dtype=np.float32)
        frame = dark[None, None, :] * (1.0 - mix) + mid[None, None, :] * mix
        cx = 0.42 + 0.18 * math.sin(t * 0.12 + scene.seed % 11)
        cy = 0.30 + 0.12 * math.cos(t * 0.09 + scene.seed % 13)
        r2 = ((self._u - cx) / 0.62) ** 2 + ((self._v - cy) / 0.55) ** 2
        glow = np.exp(-r2 * 2.6)[..., None] * (0.10 + 0.08 * scene.intensity)
        light = np.asarray(p.light, dtype=np.float32)
        frame += glow * light[None, None, :]
        vignette = np.clip(1.04 - 0.18 * (self._xn * self._xn + self._yn * self._yn), 0.65, 1.0)[..., None]
        return np.clip(frame * vignette, 0, 255).astype(np.uint8)

    def _soft_ribbon(self, frame: np.ndarray, paths: Sequence[np.ndarray], color: tuple[int, int, int], thickness: int = 2, glow: float = 0.40) -> np.ndarray:
        line = np.zeros_like(frame)
        ready = [np.asarray(p, dtype=np.int32).reshape((-1, 1, 2)) for p in paths if len(p) >= 2]
        if not ready:
            return frame
        cv2.polylines(line, ready, False, color, max(1, int(thickness)), cv2.LINE_AA)
        sigma = max(1.0, min(self.work_w, self.work_h) * 0.014)
        bloom = cv2.GaussianBlur(line, (0, 0), sigma)
        frame = cv2.addWeighted(frame, 1.0, bloom, glow, 0.0)
        return cv2.addWeighted(frame, 1.0, line, 0.52, 0.0)

    def _glow_dot(self, frame: np.ndarray, x: float, y: float, radius: int, color: tuple[int, int, int], strength: float = 0.75) -> None:
        x, y, radius = int(x), int(y), max(1, int(radius))
        if x < -radius or y < -radius or x >= self.work_w + radius or y >= self.work_h + radius:
            return
        x0, x1 = max(0, x - 3 * radius), min(self.work_w, x + 3 * radius + 1)
        y0, y1 = max(0, y - 3 * radius), min(self.work_h, y + 3 * radius + 1)
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        rr = ((xx - x) ** 2 + (yy - y) ** 2) / float(radius * radius)
        alpha = np.exp(-rr * 1.25).astype(np.float32)[..., None] * float(strength)
        col = np.asarray(color, dtype=np.float32)[None, None, :]
        roi = frame[y0:y1, x0:x1].astype(np.float32)
        frame[y0:y1, x0:x1] = np.clip(roi * (1.0 - alpha) + col * alpha, 0, 255).astype(np.uint8)
        cv2.circle(frame, (x, y), max(1, radius // 5), color, -1, cv2.LINE_AA)

    def _caption_safe(self, frame: np.ndarray) -> np.ndarray:
        a, b = self.safe_zone
        ramp = np.clip((self._v - a) / max(0.01, b - a), 0.0, 1.0)
        ramp = ramp * ramp * (3.0 - 2.0 * ramp)
        amount = (ramp * 0.46)[..., None]
        dark = np.asarray((4, 7, 13), dtype=np.float32)[None, None, :]
        base = frame.astype(np.float32) * (1.0 - amount) + dark * amount
        # Softly reduce fine detail only in the caption-safe lower band.
        blur = cv2.GaussianBlur(frame, (0, 0), max(0.8, min(self.work_w, self.work_h) * 0.006)).astype(np.float32)
        detail_mix = (ramp * 0.38)[..., None]
        return np.clip(base * (1.0 - detail_mix) + blur * detail_mix, 0, 255).astype(np.uint8)

    def _style_liquid_gradients(self, s: ScenePlan, t: float) -> np.ndarray:
        """Iridescent glass sheet with refracted folds and moving specular light."""
        base_u8 = self._base(s, t, drift=0.25)
        base = base_u8.astype(np.float32)
        p = PALETTES[s.palette]
        x, y = self._xn, self._yn
        phase0 = (s.seed % 10007) * 0.001

        # Slowly evolving domain warp: broad, unequal folds rather than a tiled sine pattern.
        wx = x + 0.24 * np.sin(2.65 * y + phase0 + t * 0.20) + 0.09 * np.sin(4.4 * y - t * 0.14 + phase0 * 0.4)
        wy = y + 0.19 * np.sin(2.20 * x - t * 0.18 + phase0 * 0.7) + 0.07 * np.cos(3.9 * x + t * 0.14 + phase0)
        fold_phase = (3.8 * wx + 4.7 * wy
                      + 0.42 * np.sin(3.1 * wx - 2.3 * wy + t * 0.16 + phase0))
        cross_phase = 2.6 * wx - 3.9 * wy + 0.32 * np.sin(2.1 * wx + 2.8 * wy + t * 0.15 + phase0 * 0.6)
        eddy_x = 0.18 * math.sin(t * 0.18 + phase0)
        eddy_y = -0.12 + 0.14 * math.cos(t * 0.14 + phase0 * 0.8)
        eddy_r = np.sqrt(((wx - eddy_x) / 0.78) ** 2 + ((wy - eddy_y) / 0.62) ** 2)
        height = (0.23 * np.sin(fold_phase + t * 0.20)
                  + 0.10 * np.sin(1.9 * fold_phase - 0.25 * np.sin(2.1 * wx + t * 0.12) + phase0 * 1.3)
                  + 0.12 * np.sin(cross_phase - t * 0.18 + phase0 * 0.2)
                  + 0.045 * np.sin(8.4 * eddy_r - t * 0.24) * np.exp(-eddy_r * 0.55)
                  + 0.028 * np.sin(8.2 * wx + 6.6 * wy - t * 0.10))

        # Surface normals drive both refraction and the moving area-light reflections.
        dhdy, dhdx = np.gradient(height, 2.0 / max(1, self.work_h - 1), 2.0 / max(1, self.work_w - 1))
        sx, sy = -0.52 * dhdx, -0.52 * dhdy
        inv_len = 1.0 / np.sqrt(sx * sx + sy * sy + 1.0)
        nx, ny, nz = sx * inv_len, sy * inv_len, inv_len
        map_x = np.clip(self._x + nx * self.work_w * 0.026, 0, self.work_w - 1).astype(np.float32)
        map_y = np.clip(self._y + ny * self.work_h * 0.026, 0, self.work_h - 1).astype(np.float32)
        refracted = cv2.remap(base_u8, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT).astype(np.float32)

        # Thin-film interference palette: graphite, sapphire, cyan, violet, magenta, amber, pearl.
        stops = np.asarray(((7, 11, 23), (13, 42, 112), (0, 157, 193), (91, 69, 178),
                            (202, 55, 143), (250, 104, 49), (250, 219, 164), (7, 11, 23)), dtype=np.float32)
        film_phase = 3.4 * wx - 2.7 * wy + 5.0 * height + 0.78 * (1.0 - nz) + phase0 + t * 0.10
        film_pos = (0.5 + 0.5 * np.sin(film_phase)).astype(np.float32)
        stop_pos = film_pos * (len(stops) - 1)
        stop_ix = np.minimum(stop_pos.astype(np.int32), len(stops) - 2)
        stop_mix = (stop_pos - stop_ix)[..., None]
        film = stops[stop_ix] * (1.0 - stop_mix) + stops[stop_ix + 1] * stop_mix
        film = film * 0.78 + np.asarray(p.accent, np.float32)[None, None, :] * 0.14 + np.asarray(p.secondary, np.float32)[None, None, :] * 0.08

        # Refracted environment remains visible through the glass; thin-film color rises on folds.
        fresnel = np.power(np.clip(1.0 - nz, 0.0, 1.0), 1.7)
        body_reflection = np.clip(0.38 + 0.38 * (0.5 + 0.5 * np.sin(fold_phase * 0.72 - t * 0.16)), 0.28, 0.82)
        surface = refracted * (1.0 - body_reflection[..., None]) + film * body_reflection[..., None]
        surface *= (0.74 + 0.24 * nz + 0.12 * np.sin(fold_phase * 0.52 + t * 0.14))[..., None]

        # Two broad, drifting lights create a soft reflection and a narrow polished edge.
        lp = t * 0.25 + phase0
        l1 = np.asarray((0.58 * math.sin(lp), -0.42 + 0.11 * math.cos(lp * 0.73), 0.72), np.float32)
        l1 /= np.linalg.norm(l1)
        l2 = np.asarray((-0.51 * math.cos(lp * 0.61 + 0.8), 0.37 * math.sin(lp * 0.57), 0.76), np.float32)
        l2 /= np.linalg.norm(l2)
        nd1 = np.clip(nx * l1[0] + ny * l1[1] + nz * l1[2], 0.0, 1.0)
        nd2 = np.clip(nx * l2[0] + ny * l2[1] + nz * l2[2], 0.0, 1.0)
        broad = np.power(nd1, 7) * 0.48 + np.power(nd2, 9) * 0.31
        tight = np.power(nd1, 54) * 0.58 + np.power(nd2, 78) * 0.30
        caustic = np.power(0.5 + 0.5 * np.cos(fold_phase * 2.6 + t * 0.30 + phase0), 6) * 0.16
        pearl = np.asarray(p.light, np.float32)[None, None, :] * 0.72 + 255.0 * 0.28
        surface += broad[..., None] * pearl * 0.72
        surface += tight[..., None] * np.asarray((255, 250, 239), np.float32)[None, None, :] * 0.78
        surface += (fresnel * 0.20 + caustic)[..., None] * film

        # Let the sheet fall away above the lower caption area; the existing safe-zone pass darkens it further.
        edge_v = 0.57 + 0.045 * np.sin(wx * 1.65 + t * 0.09 + phase0) + 0.018 * np.sin(wx * 4.0 - t * 0.07)
        mask = np.clip((edge_v - self._v) / 0.095, 0.0, 1.0)
        mask = mask * mask * (3.0 - 2.0 * mask)
        frame = base * (1.0 - mask[..., None]) + surface * mask[..., None]
        return np.clip(frame, 0, 255).astype(np.uint8)

    def _particles(self, s: ScenePlan, count: int = 72) -> tuple:
        key = (s.seed, count)
        if key not in self._particle_cache:
            rng = np.random.default_rng(s.seed)
            self._particle_cache[key] = (
                rng.random(count, dtype=np.float32), rng.random(count, dtype=np.float32),
                rng.uniform(-0.050, 0.050, count).astype(np.float32), rng.uniform(-0.055, 0.055, count).astype(np.float32),
                rng.uniform(0.0, math.tau, count).astype(np.float32), rng.uniform(0.35, 1.0, count).astype(np.float32),
            )
        return self._particle_cache[key]

    def _style_floating_particles(self, s: ScenePlan, t: float) -> np.ndarray:
        frame = self._base(s, t)
        p = PALETTES[s.palette]
        x0, y0, vx, vy, phase, depth = self._particles(s, 72)
        glow=np.zeros_like(frame); crisp=np.zeros_like(frame); bokeh=np.zeros_like(frame)
        for i in range(len(x0)):
            x = ((x0[i] + vx[i] * t + 0.022 * math.sin(t * 0.38 + phase[i])) % 1.0) * self.work_w
            y = ((y0[i] + vy[i] * t + 0.018 * math.cos(t * 0.31 + phase[i])) % 1.0) * self.work_h
            r = max(1, int((1.6 + 5.2 * depth[i]) * min(self.work_w, self.work_h) / 700))
            color = p.accent if i % 4 else p.light
            if i % 4 == 0:
                oldx = ((x0[i] + vx[i] * max(0, t - 0.42) + 0.022 * math.sin(max(0, t - 0.42) * 0.38 + phase[i])) % 1.0) * self.work_w
                oldy = ((y0[i] + vy[i] * max(0, t - 0.42) + 0.018 * math.cos(max(0, t - 0.42) * 0.31 + phase[i])) % 1.0) * self.work_h
                cv2.line(glow,(int(oldx),int(oldy)),(int(x),int(y)),color,max(1,r//2),cv2.LINE_AA)
            cv2.circle(glow,(int(x),int(y)),max(1,r*2),color,-1,cv2.LINE_AA)
            cv2.circle(crisp,(int(x),int(y)),max(1,r//3),p.light if i%4==0 else color,-1,cv2.LINE_AA)
        bloom=cv2.GaussianBlur(glow,(0,0),max(1.0,min(self.work_w,self.work_h)*.009))
        frame=cv2.addWeighted(frame,1.0,bloom,.26,0.0)
        frame=cv2.addWeighted(frame,1.0,crisp,.78,0.0)
        # Near-lens out-of-focus motes move faster than the distant star layer.
        fx,fy,fvx,fvy,fphase,fdepth=self._particles(s,6)
        for i in range(6):
            px=int(((fx[i]+fvx[i]*t*1.7+.025*math.sin(t*.25+fphase[i]))%1)*self.work_w)
            py=int((.05+.48*((fy[i]+fvy[i]*t*1.4)%1))*self.work_h)
            radius=max(8,int(self.work_w*(.035+.045*fdepth[i])))
            cv2.circle(bokeh,(px,py),radius,p.light,-1,cv2.LINE_AA)
        bokeh=cv2.GaussianBlur(bokeh,(0,0),max(2.0,min(self.work_w,self.work_h)*.035))
        return cv2.addWeighted(frame,1.0,bokeh,.24,0.0)

    def _style_geometric_structures(self, s: ScenePlan, t: float) -> np.ndarray:
        frame = self._base(s, t)
        p = PALETTES[s.palette]
        # Two nested wireframe solids rotate on different axes and depths.
        cube = np.array([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]], np.float32)
        edges = [(0,1),(1,2),(2,3),(3,0),(4,5),(5,6),(6,7),(7,4),(0,4),(1,5),(2,6),(3,7)]
        paths=[]
        for j,scale in enumerate((0.92,0.62)):
            ax=t*(0.30+0.09*j)+s.seed%9; ay=t*(0.23+0.06*j)+1.1
            rx=np.array([[1,0,0],[0,math.cos(ax),-math.sin(ax)],[0,math.sin(ax),math.cos(ax)]],np.float32)
            ry=np.array([[math.cos(ay),0,math.sin(ay)],[0,1,0],[-math.sin(ay),0,math.cos(ay)]],np.float32)
            rz=np.array([[math.cos(t*.14),-math.sin(t*.14),0],[math.sin(t*.14),math.cos(t*.14),0],[0,0,1]],np.float32)
            pts=(cube @ (rz@ry@rx).T)*scale
            z=pts[:,2]+3.1
            px=(0.5+pts[:,0]/z*0.82)*self.work_w
            py=(0.40+pts[:,1]/z*0.82)*self.work_h
            for a,b in edges:
                paths.append(np.array([[px[a],py[a]],[px[b],py[b]]]))
        frame=self._soft_ribbon(frame,paths,p.accent,max(1,self.work_w//480),0.44)
        self._glow_dot(frame,self.work_w*.5,self.work_h*.43,max(3,self.work_w//90),p.secondary,0.22)
        return frame

    def _style_volumetric_fog(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t,drift=.55).astype(np.float32)
        p=PALETTES[s.palette]
        x,y=self._xn,self._yn
        noise=(.50+.19*np.sin(x*2.7+y*1.5+t*.18+s.seed%11)
              +.15*np.sin(y*4.1-x*1.3-t*.14)
              +.09*np.sin((x+y)*7.0+t*.11+s.seed%5))
        cloud=np.zeros_like(noise)
        for i,(cx,cy,rx,ry) in enumerate(((-.45,-.12,.72,.46),(.22,.05,.62,.58),(.65,-.28,.55,.42))):
            mx=cx+.11*math.sin(t*.12+i*1.8); my=cy+.08*math.cos(t*.10+i)
            cloud+=.22*np.exp(-(((x-mx)/rx)**2+((y-my)/ry)**2)*1.8)
        density=np.clip((noise-.32)*1.05+cloud,0,.78)
        fog_color=np.asarray(p.light,np.float32)[None,None,:]
        frame=frame*(1-density[...,None]*.50)+fog_color*density[...,None]*.50
        frame=cv2.GaussianBlur(np.clip(frame,0,255).astype(np.uint8),(0,0),max(1,self.work_w*.008))
        return frame

    def _style_abstract_waveforms(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t)
        p=PALETTES[s.palette]
        xs=np.linspace(-.04*self.work_w,1.04*self.work_w,240)
        paths=[]
        for j in range(6):
            phase=t*(.42+j*.035)+j*1.1+s.seed%13
            freq=3.2+j*.34
            amp=self.work_h*(.035+.012*j)*(.7+s.intensity*.45)
            center=self.work_h*(.32+.055*j)
            y=center+amp*np.sin(xs/self.work_w*freq*math.tau+phase)+amp*.26*np.sin(xs/self.work_w*freq*2.1*math.tau-phase*.7)
            paths.append(np.column_stack((xs,y)))
        frame=self._soft_ribbon(frame,paths,p.accent,max(1,self.work_w//500),.34)
        # A sparse, thin carrier trace makes the wave read like a designed signal.
        carrier=np.column_stack((xs,self.work_h*(.44+.018*np.sin(xs/self.work_w*math.tau*2.2-t*.7))))
        return self._soft_ribbon(frame,[carrier],p.light,1,.22)

    def _style_digital_grids(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t,drift=.4)
        p=PALETTES[s.palette]
        vanish=(.50*self.work_w,.28*self.work_h)
        paths=[]
        safe_y=self.work_h*.64
        for i in range(-9,10):
            bottom_x=.5*self.work_w+i*self.work_w*.105
            xs=np.linspace(vanish[0]+i*self.work_w*.004,bottom_x,48)
            ys=np.linspace(vanish[1],safe_y,48)
            wave=np.sin(ys/self.work_h*math.tau*1.2-t*.72+i*.24)*self.work_w*.008
            paths.append(np.column_stack((xs+wave,ys)))
        for j in range(1,15):
            q=(j/18.0)
            y=vanish[1]+(self.work_h-vanish[1])*(q*q)
            if y>safe_y: continue
            ys=np.full(90,y)
            xs=np.linspace(0,self.work_w-1,90)
            wave=np.sin(xs/self.work_w*math.tau*2.0+t*.60+j)*self.work_h*.005*q
            paths.append(np.column_stack((xs,ys+wave)))
        frame=self._soft_ribbon(frame,paths,p.accent,1,.26)
        pulse_y=vanish[1]+((t*.18)%1.0)**2*(safe_y-vanish[1])
        cv2.line(frame,(0,int(pulse_y)),(self.work_w,int(pulse_y)),p.light,max(1,self.work_w//550),cv2.LINE_AA)
        return frame

    def _style_fluid_distortions(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t)
        p=PALETTES[s.palette]
        dx=(np.sin(self._yn*5.0+t*.43)+.48*np.sin((self._xn+self._yn)*7.3-t*.27))*self.work_w*.034
        dy=(np.sin(self._xn*4.2-t*.31)+.35*np.cos((self._yn-self._xn)*8.0+t*.21))*self.work_h*.028
        map_x=np.clip(self._x+dx,0,self.work_w-1).astype(np.float32)
        map_y=np.clip(self._y+dy,0,self.work_h-1).astype(np.float32)
        warped=cv2.remap(frame,map_x,map_y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT)
        phi=np.sin(self._xn*4.5+t*.35)+np.cos(self._yn*3.6-t*.28)+.45*np.sin((self._xn+self._yn)*8+t*.18)
        paths=[]
        for level in (-.55,0.05,.62):
            mask=((np.abs(phi-level)<.035)&(self._v<.59)).astype(np.uint8)*255
            contours,_=cv2.findContours(mask,cv2.RETR_LIST,cv2.CHAIN_APPROX_NONE)
            for c in contours:
                if len(c)>18:
                    paths.append(c.reshape(-1,2))
        return self._soft_ribbon(warped,paths,p.accent,max(1,self.work_w//600),.3)

    def _sphere(self, frame: np.ndarray, cx: float, cy: float, radius: int, color: tuple[int,int,int], t: float) -> None:
        r=max(3,int(radius)); x=int(cx); y=int(cy)
        self._glow_dot(frame,x,y,int(r*2.4),color,.24)
        x0,x1=max(0,x-r),min(self.work_w,x+r+1); y0,y1=max(0,y-r),min(self.work_h,y+r+1)
        yy,xx=np.mgrid[y0:y1,x0:x1].astype(np.float32)
        nx=(xx-x)/r; ny=(yy-y)/r
        d2=nx*nx+ny*ny; inside=d2<=1
        z=np.sqrt(np.clip(1-d2,0,1))
        light=np.clip(.32+.58*(-.34*nx-.44*ny+.83*z),0,1)
        spec=np.exp(-(((nx+.32)**2+(ny+.38)**2)/.055))*0.75
        col=np.asarray(color,np.float32)[None,None,:]
        orb=np.clip(col*(.28+.82*light[...,None])+255*spec[...,None],0,255)
        roi=frame[y0:y1,x0:x1].astype(np.float32)
        alpha=inside[...,None].astype(np.float32)*.96
        frame[y0:y1,x0:x1]=np.clip(roi*(1-alpha)+orb*alpha,0,255).astype(np.uint8)
        cv2.ellipse(frame,(x,y),(r,r),0,205,345,(min(255,color[0]+45),min(255,color[1]+45),min(255,color[2]+45)),max(1,r//35),cv2.LINE_AA)

    def _style_glowing_orbs(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t,drift=.3)
        p=PALETTES[s.palette]
        specs=[(.34,.35,.125,p.accent,.24),(.67,.47,.092,p.light,-.19),(.51,.23,.058,p.secondary,.31)]
        for i,(bx,by,br,col,speed) in enumerate(specs):
            cx=(bx+.065*math.sin(t*speed+s.seed%7+i))*self.work_w
            cy=(by+.070*math.cos(t*speed*.8+i*1.7))*self.work_h
            self._sphere(frame,cx,cy,max(12,int(br*min(self.work_w,self.work_h))),col,t)
        return frame

    def _style_energy_fields(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t,drift=.5)
        p=PALETTES[s.palette]
        left=(.10*self.work_w,.34*self.work_h); right=(.90*self.work_w,.37*self.work_h)
        paths=[]
        for j in range(8):
            u=np.linspace(0,1,150)
            phase=t*(.62+j*.025)+j*1.31+s.seed%17
            x=left[0]*(1-u)+right[0]*u + np.sin(u*math.pi*3+phase)*self.work_w*(.025+.005*j)
            y=left[1]*(1-u)+right[1]*u + np.sin(u*math.pi*(1.5+j*.06)+phase*1.2)*self.work_h*(.055+.012*(j%4))
            paths.append(np.column_stack((x,y)))
        for j in range(3):
            theta=t*.28+j*math.pi/3
            rx=self.work_w*(.12+.03*j); ry=self.work_h*(.055+.012*j)
            u=np.linspace(0,math.tau,180)
            paths.append(np.column_stack((self.work_w*.5+rx*np.cos(u+theta),self.work_h*.38+ry*np.sin(u+theta))))
        frame=self._soft_ribbon(frame,paths,p.accent,max(2,self.work_w//360),.72)
        self._glow_dot(frame,*left,max(6,self.work_w//36),p.light,.88)
        self._glow_dot(frame,*right,max(6,self.work_w//36),p.light,.88)
        sx,sy,vx,vy,phase,depth=self._particles(s,10)
        for i in range(10):
            u=(sx[i]+t*.18)%1.0
            x=left[0]*(1-u)+right[0]*u
            y=self.work_h*(.34+.14*math.sin(u*math.pi*2+t*.8+phase[i]))
            self._glow_dot(frame,x,y,max(2,int(self.work_w*.008*depth[i])),p.light,.72)
        return frame

    def _style_atmospheric_light_rays(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t,drift=.28).astype(np.float32)
        p=PALETTES[s.palette]
        x,y=self._u,self._v
        source_x=.43+.16*math.sin(t*.16+s.seed%9); source_y=.04
        dx=x-source_x; dy=np.maximum(.08,y-source_y)
        angle=np.arctan2(dx,dy)
        radius=np.sqrt(dx*dx+dy*dy)
        beams=np.zeros((self.work_h,self.work_w),np.float32)
        for j,ang in enumerate((-.62,-.42,-.22,0,.20,.41,.62)):
            center=ang+.10*math.sin(t*.12+j+s.seed%5)
            width=.040+.010*(j%3)
            beams += np.exp(-((angle-center)/width)**2)*np.clip(1.18-radius*.62,0,1)*(.20 if j%2 else .28)
        haze=.16*np.exp(-((y-(.48+.035*math.sin(t*.14)))/.22)**2)*(0.65+.35*np.sin(x*5+t*.12))
        light=np.asarray(p.light,np.float32)[None,None,:]
        secondary=np.asarray(p.accent,np.float32)[None,None,:]
        frame=np.clip(frame+beams[...,None]*light+haze[...,None]*secondary,0,255).astype(np.uint8)
        self._glow_dot(frame,source_x*self.work_w,source_y*self.work_h,max(10,self.work_w//24),p.light,.84)
        # Slow dust drift in the shafts.
        x0,y0,vx,vy,phase,depth=self._particles(s,30)
        for i in range(len(x0)):
            px=((x0[i]+vx[i]*t*.35)%1)*self.work_w; py=((y0[i]+vy[i]*t*.35)%1)*self.work_h
            if abs(px/self.work_w-source_x)<.24:
                self._glow_dot(frame,px,py,max(1,int(depth[i]*2)),p.accent,.28)
        return frame

    def _style_organic_flowing_shapes(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t,drift=.3)
        p=PALETTES[s.palette]
        x,y=self._xn,self._yn
        centers=[(-.44,-.42,.86),(-.18,-.22,1.0),(.17,-.31,.86),(.40,-.10,.72),(-.06,.05,.54)]
        field=np.zeros((self.work_h,self.work_w),np.float32)
        for i,(cx,cy,weight) in enumerate(centers):
            mx=cx+.15*math.sin(t*.22+i*1.4+s.seed%9)
            my=cy+.10*math.cos(t*.17+i*1.2)
            rx=.36+.045*math.sin(t*.18+i); ry=.31+.05*math.cos(t*.20+i)
            field += weight*np.exp(-(((x-mx)/rx)**2+((y-my)/ry)**2)*1.55)
        field=cv2.GaussianBlur(field,(0,0),max(.8,self.work_w*.009))
        fill=np.clip((field-.28)/.62,0,1)
        fill=fill*fill*(3-2*fill)
        edge=np.clip((field-.34)/.16,0,1)[...,None]
        c1=np.asarray(p.secondary,np.float32)[None,None,:]
        c2=np.asarray(p.accent,np.float32)[None,None,:]
        c3=np.asarray(p.light,np.float32)[None,None,:]
        shape_color=c1*(1-fill[...,None])+c2*fill[...,None]
        shape_color=shape_color*(1-edge*.25)+c3*edge*.25
        alpha=np.clip((field-.25)/.20,0,.82)[...,None]
        frame=np.clip(frame.astype(np.float32)*(1-alpha)+shape_color*alpha,0,255).astype(np.uint8)
        outline=(np.abs(field-.30)<.018).astype(np.uint8)*255
        contours,_=cv2.findContours(outline,cv2.RETR_LIST,cv2.CHAIN_APPROX_NONE)
        contours=[c for c in contours if len(c)>24]
        if contours:
            cv2.drawContours(frame,contours,-1,p.light,max(1,self.work_w//420),cv2.LINE_AA)
        # A couple of smooth tendrils make the mass read as an organism, not a cluster of circles.
        paths=[]; xs=np.linspace(.12*self.work_w,.72*self.work_w,150)
        for i in range(2):
            yy=(.30+.10*i+.055*np.sin(xs/self.work_w*math.tau*1.4+t*.20+i))*self.work_h
            paths.append(np.column_stack((xs,yy)))
        return self._soft_ribbon(frame,paths,p.light,1,.18)

    def _style_cinematic_abstract_environments(self, s: ScenePlan, t: float) -> np.ndarray:
        frame=self._base(s,t,drift=.18)
        p=PALETTES[s.palette]
        w,h=self.work_w,self.work_h
        horizon=int(h*(.52+.012*math.sin(t*.10)))
        # A warm, low horizon bloom anchors the scene while distant planes drift slowly.
        yy=np.maximum(0,1-np.abs(self._v-.48)/.22)
        frame=np.clip(frame.astype(np.float32)+yy[...,None]*np.asarray(p.light,np.float32)[None,None,:]*.20,0,255).astype(np.uint8)
        for layer in range(3):
            xs=np.linspace(-.04*w,1.04*w,120)
            phase=t*(.055+layer*.018)+layer*1.8+s.seed%7
            base_y=.36+.075*layer
            yy=(base_y+.035*np.sin(xs/w*(2.0+layer*.65)*math.tau+phase)+.012*np.sin(xs/w*7.0-phase*.7))*h
            pts=np.vstack(([0,horizon+layer*h*.055],np.column_stack((xs,yy)),[w,horizon+layer*h*.055])).astype(np.int32)
            shade=np.asarray((p.deep,p.mid,p.secondary)[layer],np.float32)
            overlay=np.zeros_like(frame); cv2.fillPoly(overlay,[pts],tuple(map(int,shade)))
            frame=cv2.addWeighted(frame,.64,overlay,.36,0)
        # A luminous portal/arch gives the shot a readable focal point in depth.
        cx=int(w*(.50+.045*math.sin(t*.10))); cy=int(h*.405); rx=int(w*.17); ry=int(h*.20)
        cv2.ellipse(frame,(cx,cy),(rx,ry),0,185,355,p.accent,max(2,w//120),cv2.LINE_AA)
        cv2.ellipse(frame,(cx,cy),(int(rx*.78),int(ry*.82)),0,190,350,p.light,max(1,w//260),cv2.LINE_AA)
        self._glow_dot(frame,cx,horizon-2,max(10,w//28),p.light,.46)
        # Two monoliths rise into the upper scene; their rim light shifts with the camera.
        for i,(cxn,scale) in enumerate(((.18,.15),(.82,.12))):
            shift=.025*math.sin(t*.085+i*1.7)
            top=.20+.035*i+.012*math.sin(t*.13+i)
            base=.61
            points=np.array([[cxn+shift-scale*.34,base],[cxn+shift-scale*.19,top],[cxn+shift+scale*.13,top+.015],[cxn+shift+scale*.31,base]],np.float32)
            points[:,0]*=w; points[:,1]*=h
            poly=points.astype(np.int32).reshape((-1,1,2))
            cv2.fillPoly(frame,[poly],p.deep)
            cv2.polylines(frame,[poly],True,p.accent,max(1,w//300),cv2.LINE_AA)
        # Parallax motes remain above the caption-safe lower third.
        x0,y0,vx,vy,phase,depth=self._particles(s,14)
        for i in range(14):
            px=((x0[i]+vx[i]*t*.25)%1)*w
            py=(.10+.48*((y0[i]+vy[i]*t*.2)%1))*h
            self._glow_dot(frame,px,py,max(1,int(w*.004*depth[i])),p.light,.28)
        cv2.line(frame,(0,horizon),(w,horizon),p.accent,max(1,w//520),cv2.LINE_AA)
        return frame

    def _blur_layer(self, img: np.ndarray, sigma: float) -> np.ndarray:
        """Gaussian glow computed at reduced resolution for large sigmas."""
        w, h = self.work_w, self.work_h
        sigma = float(sigma)
        f = max(1, int(round(sigma / 2.0)))
        if f <= 1:
            return cv2.GaussianBlur(img, (0, 0), max(0.5, sigma)).astype(np.float32)
        sw, sh = max(8, w // f), max(8, h // f)
        small = cv2.resize(img, (sw, sh), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), max(0.5, sigma / f))
        return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)

    # ── neon abstract art styles ─────────────────────────────────────────────
    def _style_neon_fiber_flow(self, s: ScenePlan, t: float) -> np.ndarray:
        """Glowing filament trails streaming through drifting vortices."""
        w, h = self.work_w, self.work_h
        _name, theme = _neon_theme(s.seed, "fiber")
        neon = [np.asarray(c, np.float32) for c in theme["neon"]]
        rng = np.random.default_rng((s.seed * 2654435761 + 11) & 0xFFFFFFFF)
        out = np.empty((h, w, 3), np.float32)
        out[:] = np.asarray(theme["base"], np.float32)
        for i in range(2):
            gx = 0.34 + 0.32 * i + 0.07 * math.sin(t * 0.08 + i * 1.9 + (s.seed % 7))
            gy = 0.34 + 0.16 * i
            glow = np.exp(-(((self._u - gx) / 0.72) ** 2 + ((self._v - gy) / 0.60) ** 2) * 2.1)
            out = out + glow[..., None] * np.asarray(theme["ink"], np.float32) * 1.25
            out = out + glow[..., None] ** 2 * neon[(i * 2 + 1) % len(neon)] * 0.16
        n_lines = 230
        sx = rng.random(n_lines).astype(np.float32)
        sy = rng.random(n_lines).astype(np.float32)
        phases = rng.random(4).astype(np.float32) * 6.28318
        vortices = []
        for _ in range(3):
            vortices.append((0.22 + 0.56 * float(rng.random()), 0.20 + 0.44 * float(rng.random()),
                             (0.85 + 0.5 * float(rng.random())) * (1.0 if rng.random() > 0.35 else -1.0),
                             0.16 + 0.13 * float(rng.random()), float(rng.random()) * 6.28))
        line_cols = []
        line_w = []
        for i in range(n_lines):
            c = neon[int(rng.integers(0, len(neon)))]
            bright = 0.50 + 0.45 * float(rng.random())
            line_cols.append(tuple(int(min(255, v * bright)) for v in c))
            r_w = float(rng.random())
            if w >= 320 and r_w < 0.08:
                line_w.append(3)
            elif w >= 320 and r_w < 0.26:
                line_w.append(2)
            else:
                line_w.append(1)
        steps = 34
        step_len = max(2.2, min(w, h) * 0.032)
        xs = sx * float(w)
        ys = sy * float(h)
        px = np.empty((n_lines, steps + 1), np.float32)
        py = np.empty((n_lines, steps + 1), np.float32)
        px[:, 0] = xs
        py[:, 0] = ys
        aspect = float(h) / float(w)

        def _angles(x, y, time_):
            a = 1.25 * np.sin(y * 5.2 + 0.55 * np.sin(x * 2.1 + time_ * 0.21 + phases[0]) + phases[1])
            a = a + 0.85 * np.cos(x * 4.1 - time_ * 0.24 + 1.35 * np.sin(y * 2.7 + phases[2]))
            a = a + 0.45 * np.sin((x + y) * 7.4 + time_ * 0.36 + phases[3])
            vx = np.cos(a)
            vy = np.sin(a)
            for (ux, uy, strength, rad, orb) in vortices:
                cx = ux + 0.09 * math.cos(time_ * 0.11 + orb)
                cy = uy + 0.09 * math.sin(time_ * 0.09 + orb * 1.4)
                dx = x - cx
                dy = (y - cy) * aspect
                d2 = dx * dx + dy * dy
                g = strength * np.exp(-d2 / (rad * rad)) / (np.sqrt(d2) + 1e-3)
                vx = vx + g * (-dy) * 0.9
                vy = vy + g * (dx) * 0.9
            return np.arctan2(vy, vx)

        for k in range(steps):
            ang = _angles(xs / float(w), ys / float(h), t + k * 0.012)
            xs = xs + np.cos(ang) * step_len
            ys = ys + np.sin(ang) * step_len
            px[:, k + 1] = xs
            py[:, k + 1] = ys
        layer = np.zeros((h, w, 3), np.uint8)
        core = np.zeros((h, w), np.uint8)
        for i in range(n_lines):
            pts = np.column_stack((px[i], py[i])).astype(np.int32).reshape((-1, 1, 2))
            cv2.polylines(layer, [pts], False, line_cols[i], line_w[i], cv2.LINE_AA)
            if i % 12 == 0:
                cv2.polylines(core, [pts], False, 255, 1, cv2.LINE_AA)
        lf = layer.astype(np.float32)
        g1 = self._blur_layer(layer, max(1.0, w * 0.0075))
        g2 = self._blur_layer(layer, max(2.2, w * 0.024))
        out = out + lf * 0.95 + g1 * 1.15 + g2 * 0.80
        if core.any():
            cg = self._blur_layer(core, max(0.7, w * 0.004))
            out = out + cg[..., None] * 0.55
        vig = np.clip(1.06 - 0.24 * (self._xn * self._xn + self._yn * self._yn), 0.62, 1.0)
        out = out * vig[..., None]
        return np.clip(out, 0, 255).astype(np.uint8)

    def _style_neon_marbling(self, s: ScenePlan, t: float) -> np.ndarray:
        """Liquid neon paint marbling: warped colour bands with dark contour strata."""
        _name, theme = _neon_theme(s.seed, "marble")
        lut = _theme_lut(theme)
        n = lut.shape[0]
        x, y = self._xn, self._yn
        rng = np.random.default_rng((s.seed * 40503 + 7) & 0xFFFFFFFF)
        p = rng.random(8).astype(np.float32) * 6.28318
        t1 = t * 0.24
        t2 = t * 0.19
        t3 = t * 0.31
        wx = x + 0.58 * np.sin(1.9 * y + 0.35 * np.sin(1.3 * x + t1 + p[0]) + t1 + p[1]) + 0.26 * np.sin(3.7 * x - t2 + p[2])
        wy = y + 0.58 * np.cos(1.7 * x - t2 * 0.8 + 0.35 * np.cos(1.4 * y + t1 + p[3]) + p[4]) + 0.26 * np.cos(3.3 * y + t3 + p[5])
        sx = wx + 0.30 * np.sin(2.8 * wy + t3 + p[6])
        sy = wy + 0.30 * np.cos(2.6 * wx - t2 * 1.2 + p[7])
        phi = 2.3 * sx + 1.15 * np.sin(2.4 * sy + 0.45 * t + p[1]) + 0.55 * np.sin(4.6 * sy - 0.35 * t + p[2])
        frac = 0.5 + 0.5 * np.sin(phi * 1.9 + 0.8 * np.sin(1.6 * sx - 0.3 * t + p[3]))
        idx = np.clip(((frac + 0.18 * frac * frac) * (n - 1)).astype(np.int32), 0, n - 1)
        rgb = lut[idx]
        c = np.sin(phi * 3.2 + 0.55 * np.sin(2.2 * sy + t * 0.4 + p[4]))
        vein = np.clip(1.0 - np.abs(c) / 0.28, 0.0, 1.0)
        vein = vein * vein
        rgb = rgb * (1.0 - 0.70 * vein[..., None])
        sheen = np.clip(np.sin(phi * 1.3 + 1.4 * sy + 0.5 * t + p[5]), 0.0, 1.0) ** 9
        rgb = rgb + sheen[..., None] * np.asarray(theme["light"], np.float32) * 0.42
        vig = np.clip(1.05 - 0.20 * (self._xn * self._xn + self._yn * self._yn), 0.66, 1.0)
        rgb = rgb * vig[..., None]
        return np.clip(rgb, 0, 255).astype(np.uint8)

    def _style_neon_splash_paint(self, s: ScenePlan, t: float) -> np.ndarray:
        """Neon ink burst: organic paint silhouette with marbled colour, drips, splatter."""
        w, h = self.work_w, self.work_h
        _name, theme = _neon_theme(s.seed, "splash")
        neon_t = [tuple(int(v) for v in c) for c in theme["neon"]]
        lut = _theme_lut(theme)
        n_lut = lut.shape[0]
        u, v = self._u, self._v
        rng = np.random.default_rng((s.seed * 69069 + 0x5A17) & 0xFFFFFFFF)
        q = (rng.random(10).astype(np.float32) * 6.28318)
        out = np.empty((h, w, 3), np.float32)
        out[:] = np.asarray(theme["base"], np.float32)
        for i in range(2):
            gx = 0.34 + 0.32 * i + 0.07 * math.sin(t * 0.10 + i * 1.7 + (s.seed % 5))
            gy = 0.30 + 0.12 * i
            g = np.exp(-(((u - gx) / 0.48) ** 2 + ((v - gy) / 0.44) ** 2) * 2.2)
            out = out + g[..., None] * np.asarray(theme["ink"], np.float32) * 1.15
            out = out + g[..., None] ** 2 * np.asarray(theme["neon"][(i * 2) % len(theme["neon"])], np.float32) * 0.10

        # organic crown silhouette (signed pseudo-distance field)
        cx = 0.40 + 0.20 * float(rng.random())
        cy = 0.33 + 0.10 * float(rng.random())
        rx = 0.30 + 0.08 * float(rng.random())
        ry = 0.23 + 0.07 * float(rng.random())
        du = (u - cx) / rx
        dv = (v - cy) / ry
        rr = np.sqrt(du * du + dv * dv)
        th = np.arctan2(dv, du)
        lobes = (1.0 + 0.24 * np.sin(3 * th + 0.30 * t + q[0]) + 0.14 * np.sin(5 * th - 0.22 * t + q[1])
                 + 0.08 * np.sin(8 * th + 0.40 * t + q[2]))
        F = (lobes - rr) * 2.6
        # pouring drips extending the silhouette downward
        n_streams = 5 + int(float(rng.random()) * 3)
        for j in range(n_streams):
            frac = (j + 0.5) / n_streams
            xj = cx + (frac - 0.5) * rx * 1.78
            topj = cy + ry * 0.30 + 0.05 * float(rng.random())
            len_scale = 0.55 + 0.45 * float(rng.random())
            lenj = (0.26 + 0.44 * (0.5 + 0.5 * math.sin(t * 0.30 + q[3 + j % 5] + j * 1.3))) * len_scale
            lenj = max(0.05, min(lenj, 0.965 - topj))
            wj = (0.026 + 0.022 * float(rng.random())) * (0.88 + 0.24 * math.cos(t * 0.45 + j + q[4 + j % 4]))
            yfrac = np.clip((v - topj) / lenj, 0.0, 1.0)
            dxj = u - xj - 0.020 * np.sin(v * 16.0 + j * 1.9 + t * 0.6) * yfrac
            hwj = wj * (1.0 - 0.32 * yfrac) * (0.80 + 0.28 * np.sin(yfrac * 6.5 + j * 1.1 + q[5 + j % 3]))
            Fdj = (hwj - np.abs(dxj)) * 7.0
            Fdj = np.minimum(Fdj, (topj + lenj + hwj * 0.9 - v) * 7.0)
            Fdj = np.where(v < topj - 0.015, -1.0, Fdj)
            F = np.maximum(F, Fdj)

        # marbled neon colour inside the paint
        wx = u + 0.34 * np.sin(3.1 * v + 0.22 * t + q[6]) + 0.16 * np.sin(5.3 * u - 0.17 * t + q[7])
        wy = v + 0.34 * np.cos(2.8 * u - 0.20 * t + q[8]) + 0.16 * np.cos(4.6 * v + 0.24 * t + q[9])
        phi = 3.2 * wx + 1.4 * np.sin(3.0 * wy + 0.45 * t + q[0]) + 0.65 * np.sin(4.8 * wy - 0.35 * t + q[1])
        frac = 0.5 + 0.5 * np.sin(phi * 1.5)
        idx = np.clip(((frac + 0.15 * frac * frac) * (n_lut - 1)).astype(np.int32), 0, n_lut - 1)
        rgb = lut[idx]
        c = np.sin(phi * 2.7 + 0.5 * np.sin(2.4 * wy + t * 0.4 + q[2]))
        vein = np.clip(1.0 - np.abs(c) / 0.30, 0.0, 1.0)
        vein = vein * vein
        rgb = rgb * (1.0 - 0.62 * vein[..., None])
        sheen = np.clip(np.sin(phi * 1.1 + 2.0 * wy + 0.6 * t + q[3]), 0.0, 1.0) ** 10
        rgb = rgb + sheen[..., None] * np.asarray(theme["light"], np.float32) * 0.35
        rim = np.exp(-((F - 0.10) / 0.09) ** 2)
        rgb = rgb + rim[..., None] * np.asarray(theme["light"], np.float32) * 0.50

        alpha = np.clip(F / 0.10, 0.0, 1.0)
        alpha = alpha * alpha * (3.0 - 2.0 * alpha)
        glow_a = self._blur_layer((alpha * 255.0).astype(np.uint8), max(2.0, w * 0.022))
        tint = (np.asarray(neon_t[0], np.float32) * 0.55 + np.asarray(neon_t[3 % len(neon_t)], np.float32) * 0.45)
        out = out + (glow_a / 255.0)[..., None] * tint * 1.05
        out = out * (1.0 - alpha[..., None]) + rgb * alpha[..., None]
        frame = np.clip(out, 0, 255).astype(np.uint8)

        # flung splatter droplets around the crown
        ang0 = float(rng.random()) * 6.28
        for j in range(120):
            a = ang0 + j * 2.39996
            hsh = (j * 2654435761) & 0xFFFFFFFF
            u1 = ((hsh >> 8) & 0xFFFF) / 65535.0
            u2 = ((hsh >> 16) & 0xFFFF) / 65535.0
            dist = (0.30 + 0.62 * ((j * 0.6180339 + ang0 * 0.37) % 1.0)) * (0.72 + 0.42 * u1)
            drift = 1.0 + 0.04 * math.sin(t * 0.5 + j * 0.7)
            px = (cx + math.cos(a) * dist * 1.05 * drift) * w
            py = (cy + math.sin(a) * dist * 0.86 * drift) * h
            if not (-4 < px < w + 4 and -4 < py < h + 4):
                continue
            rad = max(1, int(round((0.8 + 3.0 * u2 * u2) * (w / 432.0) * (0.8 + 0.25 * math.sin(t * 1.0 + j)))))
            dcol = neon_t[(j * 7 + int(s.seed)) % len(neon_t)]
            if u2 > 0.70 and rad > 1:
                cv2.ellipse(frame, (int(px), int(py)), (max(1, int(rad * 0.5)), int(rad * 1.6)),
                            math.degrees(a) * 0.15 + 90, 0, 360, dcol, -1, cv2.LINE_AA)
            else:
                cv2.circle(frame, (int(px), int(py)), rad, dcol, -1, cv2.LINE_AA)
        vig = np.clip(1.06 - 0.22 * (self._xn * self._xn + self._yn * self._yn), 0.62, 1.0)
        return np.clip(frame.astype(np.float32) * vig[..., None], 0, 255).astype(np.uint8)

    def _style_neon_pop_mosaic(self, s: ScenePlan, t: float) -> np.ndarray:
        """Dense pop-art mosaic: wobbling jittered cells with animated motifs."""
        w, h = self.work_w, self.work_h
        _name, theme = _neon_theme(s.seed, "pop")
        neon = [tuple(int(v) for v in c) for c in theme["neon"]]
        light = tuple(int(v) for v in theme["light"])
        ink = tuple(int(v) for v in theme["ink"])
        rng = np.random.default_rng((s.seed * 31337 + 0x70F0A) & 0xFFFFFFFF)
        cols = 6
        rows = max(4, int(round(cols * float(h) / float(w))))
        gw, gh = cols + 1, rows + 1
        jx = (rng.random((gh, gw), dtype=np.float32) - 0.5) * 0.44
        jy = (rng.random((gh, gw), dtype=np.float32) - 0.5) * 0.44
        phx = rng.random((gh, gw), dtype=np.float32) * 6.28
        phy = rng.random((gh, gw), dtype=np.float32) * 6.28
        motif = rng.integers(0, 7, size=(rows, cols))
        ci = rng.integers(0, len(neon), size=(rows, cols))
        ci2 = rng.integers(0, len(neon), size=(rows, cols))
        cph = rng.random((rows, cols), dtype=np.float32) * 6.28
        cspd = 0.45 + rng.random((rows, cols), dtype=np.float32) * 0.65
        cw, ch = w / float(cols), h / float(rows)
        xs = np.empty((gh, gw), np.float32)
        ys = np.empty((gh, gw), np.float32)
        for r in range(gh):
            for c in range(gw):
                ax = 0.5 if 0 < c < cols else 0.0
                ay = 0.5 if 0 < r < rows else 0.0
                xs[r, c] = (c + ax * (jx[r, c] + 0.05 * math.sin(t * 0.5 + phx[r, c]))) * cw
                ys[r, c] = (r + ay * (jy[r, c] + 0.05 * math.cos(t * 0.46 + phy[r, c]))) * ch
        img = np.empty((h, w, 3), np.uint8)
        img[:] = np.asarray(ink, np.uint8)
        line_t = max(1, w // 620)
        for r in range(rows):
            for c in range(cols):
                quad = np.array([[xs[r, c], ys[r, c]], [xs[r, c + 1], ys[r, c + 1]],
                                 [xs[r + 1, c + 1], ys[r + 1, c + 1]], [xs[r + 1, c], ys[r + 1, c]]], np.int32)
                x0 = max(0, int(quad[:, 0].min()) - 2)
                x1 = min(w, int(quad[:, 0].max()) + 3)
                y0 = max(0, int(quad[:, 1].min()) - 2)
                y1 = min(h, int(quad[:, 1].max()) + 3)
                rw_, rh_ = x1 - x0, y1 - y0
                if rw_ < 4 or rh_ < 4:
                    continue
                mask = np.zeros((rh_, rw_), np.uint8)
                q = quad - np.array([x0, y0], np.int32)
                cv2.fillPoly(mask, [q], 255)
                col = neon[int(ci[r, c])]
                col2 = neon[int(ci2[r, c])]
                if col2 == col:
                    col2 = neon[(int(ci[r, c]) + 1) % len(neon)]
                tile = np.empty((rh_, rw_, 3), np.uint8)
                tile[:] = col
                mm = int(motif[r, c])
                ph = float(cph[r, c] + t * cspd[r, c])
                rr = min(rw_, rh_) * 0.42
                cx_, cy_ = rw_ * 0.5, rh_ * 0.5
                if mm == 0:
                    for k_ in range(1, 4):
                        rad = int(rr * (0.30 + 0.24 * k_) + rr * 0.05 * math.sin(ph + k_))
                        if rad > 1:
                            cv2.circle(tile, (int(cx_), int(cy_)), rad, col2, max(2, int(rr * 0.17)), cv2.LINE_AA)
                    cv2.circle(tile, (int(cx_), int(cy_)), max(1, int(rr * 0.16)), light, -1, cv2.LINE_AA)
                elif mm == 1:
                    yy_, xx_ = np.mgrid[0:rh_, 0:rw_].astype(np.float32)
                    stripe = np.sin((xx_ * 0.75 + yy_) * (math.tau / max(8.0, rr * 0.62)) + ph * 1.5) > 0.0
                    tile[stripe] = col2
                elif mm == 2:
                    for gy_ in range(3):
                        for gx_ in range(3):
                            rad = int(rr * 0.20 * (0.7 + 0.4 * math.sin(ph + gx_ * 0.9 + gy_ * 1.3)))
                            if rad > 0:
                                cv2.circle(tile, (int(rw_ * (0.2 + 0.3 * gx_)), int(rh_ * (0.2 + 0.3 * gy_))), max(1, rad),
                                           col2 if (gx_ + gy_) % 2 == 0 else light, -1, cv2.LINE_AA)
                elif mm == 3:
                    for k_ in range(3):
                        rad = int(rr * (0.55 + 0.32 * k_) + rr * 0.06 * math.sin(ph + k_ * 1.1))
                        cv2.circle(tile, (0, rh_), rad, col2, max(2, int(rr * 0.15)), cv2.LINE_AA)
                    cv2.circle(tile, (rw_, 0), max(1, int(rr * 0.22)), light, -1, cv2.LINE_AA)
                elif mm == 4:
                    block = max(4, int(min(rw_, rh_) / 4))
                    yy_, xx_ = np.mgrid[0:rh_, 0:rw_]
                    shift = int(t * 0.6 + cph[r, c]) % 2
                    chk = ((xx_ // block + yy_ // block + shift) % 2) == 0
                    tile[chk] = col2
                elif mm == 5:
                    xs_ = np.arange(rw_, dtype=np.float32)
                    for k_ in range(4):
                        yl = rh_ * (0.18 + 0.21 * k_) + rr * 0.22 * np.sin(xs_ / rw_ * math.tau * 1.5 + ph + k_ * 0.8)
                        pts_ = np.column_stack((xs_, yl)).astype(np.int32).reshape((-1, 1, 2))
                        cv2.polylines(tile, [pts_], False, col2, max(2, int(rr * 0.15)), cv2.LINE_AA)
                else:
                    pts_ = []
                    for k_ in range(3):
                        a = ph * 0.4 + k_ * math.tau / 3
                        pts_.append((int(cx_ + math.cos(a) * rr * 1.15), int(cy_ + math.sin(a) * rr * 1.15)))
                    cv2.fillPoly(tile, [np.array(pts_, np.int32).reshape((-1, 1, 2))], col2, cv2.LINE_AA)
                    cv2.circle(tile, (int(cx_), int(cy_)), max(1, int(rr * 0.2)), light, -1, cv2.LINE_AA)
                target = img[y0:y1, x0:x1]
                m3 = mask.astype(bool)[..., None]
                target[:] = np.where(m3, tile, target)
                cv2.polylines(img, [quad.reshape((-1, 1, 2))], True, ink, line_t, cv2.LINE_AA)
        for i in range(10):
            ax = w * float(rng.random())
            ay = h * float(rng.random())
            col = neon[int(rng.integers(0, len(neon)))]
            rad = max(2, int((4 + 6 * float(rng.random())) * w / 432.0 * (0.8 + 0.2 * math.sin(t * 0.8 + i))))
            cv2.circle(img, (int(ax), int(ay)), rad, col, max(1, w // 300), cv2.LINE_AA)
        return img

    # ── generative art composer (unique per scene seed) ─────────────────────
    def _gen_palette(self, seed: int) -> dict:
        """Synthesise a harmonious neon palette from a seed (no fixed theme list)."""
        import colorsys
        rng = np.random.default_rng((int(seed) * 2246822519 + 0x9E37) & 0xFFFFFFFF)
        hue = float(rng.random())
        scheme = int(rng.integers(0, 4))
        offs_sets = (
            (0.0, 0.07, 0.15, 0.24, 0.33, -0.07),      # analogous
            (0.0, 0.10, 0.44, 0.54, 0.72, 0.86),       # split complementary
            (0.0, 0.33, 0.67, 0.15, 0.50, 0.82),       # triad
            (0.0, 0.50, 0.06, 0.56, 0.25, 0.78),       # complementary
        )
        offs = offs_sets[scheme]
        sat = 0.80 + 0.20 * float(rng.random())

        def hsv(h, s_, v_):
            r, g, b = colorsys.hsv_to_rgb(h % 1.0, min(1.0, max(0.0, s_)), min(1.0, max(0.0, v_)))
            return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))

        neon = tuple(
            hsv(hue + o, sat * (0.82 + 0.18 * ((i * 2) % 3) / 2.0), 0.90 + 0.10 * (1.0 if i % 2 else 0.5))
            for i, o in enumerate(offs)
        )
        deep = hsv(hue + offs[1] * 0.5, 0.70, 0.06 + 0.05 * float(rng.random()))
        ink = hsv(hue + offs[2] * 0.5, 0.80, 0.12 + 0.06 * float(rng.random()))
        light = (252, 250, 255) if float(rng.random()) < 0.55 else (255, 251, 238)
        lut = tuple(neon) + (deep,)
        return {"name": "generative", "base": deep, "ink": ink, "neon": neon, "light": light, "lut": lut}

    def _gen_glow_dot(self, canvas: np.ndarray, cx: float, cy: float, radius: float,
                      color: np.ndarray, strength: float) -> None:
        r = max(1.5, float(radius))
        x0 = max(0, int(cx - 3 * r)); x1 = min(self.work_w, int(cx + 3 * r) + 1)
        y0 = max(0, int(cy - 3 * r)); y1 = min(self.work_h, int(cy + 3 * r) + 1)
        if x0 >= x1 or y0 >= y1:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        rr = ((xx - cx) ** 2 + (yy - cy) ** 2) / (r * r)
        alpha = np.exp(-rr * 1.25).astype(np.float32)[..., None] * float(strength)
        canvas[y0:y1, x0:x1] += alpha * color

    def _gen_orb(self, canvas: np.ndarray, cx: float, cy: float, radius: float,
                 color: np.ndarray, light, t: float, phase: float, glossy: bool) -> None:
        r = max(3.0, float(radius))
        x0 = max(0, int(cx - 3.0 * r)); x1 = min(self.work_w, int(cx + 3.0 * r) + 1)
        y0 = max(0, int(cy - 3.0 * r)); y1 = min(self.work_h, int(cy + 3.0 * r) + 1)
        if x0 >= x1 or y0 >= y1:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        nx = (xx - cx) / r; ny = (yy - cy) / r
        d2 = nx * nx + ny * ny
        rr_ = np.sqrt(np.maximum(d2, 1e-6))
        ang = np.arctan2(ny, nx)
        light_v = np.asarray(light, np.float32)
        # luminous additive orb: soft atmosphere, fiery body, bright rim; all terms decay to zero
        halo = np.exp(-d2 * 0.62) * 0.42
        body = np.exp(-d2 * 2.9)
        rim = np.exp(-((rr_ - 0.86) / 0.085) ** 2)
        swirl = 0.5 + 0.5 * np.sin(4.5 * rr_ + 2.2 * ang + phase + t * 0.5)
        hi = np.clip(color * 0.55 + light_v * 0.55, 0, 255)
        tint = color * (1.0 - swirl[..., None] * 0.55) + hi * (swirl[..., None] * 0.55)
        add = (tint * (1.05 * body[..., None]) + rim[..., None] * light_v * (0.60 if glossy else 0.22)
               + halo[..., None] * color)
        canvas[y0:y1, x0:x1] += add * 0.92

    def _gen_ring(self, canvas: np.ndarray, cx: float, cy: float, radius: float,
                  color: np.ndarray, t: float, phase: float) -> None:
        R = max(4.0, float(radius))
        pad = int(R * 1.3) + 2
        x0 = max(0, int(cx - pad)); x1 = min(self.work_w, int(cx + pad) + 1)
        y0 = max(0, int(cy - pad)); y1 = min(self.work_h, int(cy + pad) + 1)
        if x0 >= x1 or y0 >= y1:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        dx = xx - cx; dy = yy - cy
        rr = np.sqrt(dx * dx + dy * dy)
        ang = np.arctan2(dy, dx)
        Rw = R * (1.0 + 0.035 * np.sin(3 * ang + t * 0.5 + phase) + 0.015 * np.sin(5 * ang - t * 0.3 + phase * 1.7))
        band = np.exp(-((rr - Rw) / max(1.5, R * 0.055)) ** 2)
        canvas[y0:y1, x0:x1] += band[..., None] * color * 0.55

    def _gen_paint(self, s: ScenePlan, t: float, theme: dict) -> np.ndarray:
        """Procedural marbled fluid-paint field with random warps and palette."""
        lut = _theme_lut(theme)
        n = lut.shape[0]
        x, y = self._xn, self._yn
        rng = np.random.default_rng((s.seed * 40503 + 21) & 0xFFFFFFFF)
        n_waves = 2 + int(rng.integers(0, 2))
        waves = []
        for _ in range(n_waves):
            waves.append((1.2 + 3.0 * float(rng.random()), 1.2 + 3.0 * float(rng.random()),
                          0.12 + 0.26 * float(rng.random()), (1.0 if rng.random() > 0.5 else -1.0),
                          float(rng.random()) * 6.283, 0.35 + 0.5 * float(rng.random())))
        q = rng.random(8).astype(np.float32) * 6.283
        wx = x
        wy = y
        for (fx, fy, sp, sgn, ph, amp) in waves:
            wx = wx + amp * 0.42 * np.sin(fy * y + sgn * t * sp + ph + 0.35 * np.sin(fx * x + sgn * t * sp * 0.6 + ph * 0.8))
            wy = wy + amp * 0.42 * np.cos(fx * x - sgn * t * sp * 0.8 + ph * 1.3 + 0.35 * np.cos(fy * y + sgn * t * sp * 0.7 + ph))
        band = 1.25 + 1.35 * float(rng.random())
        phi = (1.15 * band * wx
               + (0.7 + 0.6 * float(rng.random())) * np.sin((1.6 + 1.2 * float(rng.random())) * wy + 0.42 * t + q[0])
               + 0.45 * np.sin((2.2 + 2.2 * float(rng.random())) * wy - 0.32 * t + q[1]))
        frac = 0.5 + 0.5 * np.sin(phi * (1.2 + 0.9 * float(rng.random())) + 0.7 * np.sin(1.4 * wx - 0.28 * t + q[2]))
        idx = np.clip(((frac + 0.16 * frac * frac) * (n - 1)).astype(np.int32), 0, n - 1)
        rgb = lut[idx]
        vein_density = 2.2 + 1.6 * float(rng.random())
        c = np.sin(phi * vein_density + 0.5 * np.sin(2.0 * wy + t * 0.35 + q[3]))
        vein_w = 0.22 + 0.12 * float(rng.random())
        vein = np.clip(1.0 - np.abs(c) / vein_w, 0.0, 1.0)
        vein = vein * vein
        rgb = rgb * (1.0 - (0.58 + 0.16 * float(rng.random())) * vein[..., None])
        sheen = np.clip(np.sin(phi * 1.1 + 1.3 * wy + 0.45 * t + q[4]), 0.0, 1.0) ** 9
        rgb = rgb + sheen[..., None] * np.asarray(theme["light"], np.float32) * (0.28 + 0.2 * float(rng.random()))
        vig = np.clip(1.05 - 0.20 * (self._xn ** 2 + self._yn ** 2), 0.65, 1.0)
        return np.clip(rgb * vig[..., None], 0, 255).astype(np.uint8)

    def _gen_flow(self, s: ScenePlan, t: float, theme: dict) -> np.ndarray:
        """Randomised filament streamlines through a drifting flow field."""
        w, h = self.work_w, self.work_h
        neon = [np.asarray(c, np.float32) for c in theme["neon"]]
        rng = np.random.default_rng((s.seed * 2654435761 + 33) & 0xFFFFFFFF)
        out = np.empty((h, w, 3), np.float32)
        out[:] = np.asarray(theme["base"], np.float32)
        n_glow = 1 + int(rng.integers(0, 2))
        for i in range(n_glow):
            gx = 0.25 + 0.5 * float(rng.random()); gy = 0.22 + 0.4 * float(rng.random())
            gr = 0.45 + 0.3 * float(rng.random())
            sp = 0.05 + 0.08 * float(rng.random()); ph = float(rng.random()) * 6.28
            gcx = gx + 0.06 * math.sin(t * sp + ph)
            glow = np.exp(-(((self._u - gcx) / gr) ** 2 + ((self._v - gy) / (gr * 0.85)) ** 2) * 2.0)
            out = out + glow[..., None] * np.asarray(theme["ink"], np.float32) * 1.3
            out = out + glow[..., None] ** 2 * neon[int(rng.integers(0, len(neon)))] * 0.18
        n_lines = 130 + int(rng.integers(0, 190))
        steps = 22 + int(rng.integers(0, 15))
        step_len = max(2.2, min(w, h) * (0.024 + 0.016 * float(rng.random())))
        phases = rng.random(6).astype(np.float32) * 6.28318
        fr = rng.random(6).astype(np.float32) * 2.6 + 2.6
        spd = (rng.random(4).astype(np.float32) - 0.5) * 0.75
        n_vort = 1 + int(rng.integers(0, 4))
        vortices = []
        for _ in range(n_vort):
            vortices.append((0.15 + 0.7 * float(rng.random()), 0.15 + 0.7 * float(rng.random()),
                             (0.7 + 0.7 * float(rng.random())) * (1.0 if rng.random() > 0.4 else -1.0),
                             0.14 + 0.18 * float(rng.random()), float(rng.random()) * 6.28))
        sx = rng.random(n_lines).astype(np.float32)
        sy = rng.random(n_lines).astype(np.float32)
        line_cols, line_w = [], []
        for i in range(n_lines):
            c = neon[int(rng.integers(0, len(neon)))]
            bright = 0.30 + 0.50 * float(rng.random())
            line_cols.append(tuple(int(min(255, v * bright)) for v in c))
            r_w = float(rng.random())
            if w >= 320 and r_w < 0.10:
                line_w.append(3)
            elif w >= 320 and r_w < 0.30:
                line_w.append(2)
            else:
                line_w.append(1)
        aspect = float(h) / float(w)
        xs = sx * float(w); ys = sy * float(h)
        px = np.empty((n_lines, steps + 1), np.float32)
        py = np.empty((n_lines, steps + 1), np.float32)
        px[:, 0] = xs; py[:, 0] = ys

        def _angles(x, y, time_):
            a = 1.15 * np.sin(y * fr[0] + 0.5 * np.sin(x * (fr[1] * 0.5) + time_ * spd[0] + phases[0]) + phases[1])
            a = a + 0.85 * np.cos(x * fr[2] - time_ * spd[1] + 1.2 * np.sin(y * (fr[3] * 0.5) + phases[2]))
            a = a + 0.45 * np.sin((x + y) * fr[4] + time_ * spd[2] + phases[3])
            vx = np.cos(a); vy = np.sin(a)
            for (ux, uy, strength, rad, orb) in vortices:
                cx = ux + 0.08 * math.cos(time_ * 0.11 + orb)
                cy = uy + 0.08 * math.sin(time_ * 0.10 + orb * 1.4)
                dx = x - cx; dy = (y - cy) * aspect
                d2 = dx * dx + dy * dy
                g = strength * np.exp(-d2 / (rad * rad)) / (np.sqrt(d2) + 1e-3)
                vx = vx + g * (-dy) * 0.85
                vy = vy + g * dx * 0.85
            return np.arctan2(vy, vx)

        for k in range(steps):
            ang = _angles(xs / float(w), ys / float(h), t + k * 0.012)
            xs = xs + np.cos(ang) * step_len
            ys = ys + np.sin(ang) * step_len
            px[:, k + 1] = xs; py[:, k + 1] = ys
        layer = np.zeros((h, w, 3), np.uint8)
        core = np.zeros((h, w), np.uint8)
        for i in range(n_lines):
            pts = np.column_stack((px[i], py[i])).astype(np.int32).reshape((-1, 1, 2))
            cv2.polylines(layer, [pts], False, line_cols[i], line_w[i], cv2.LINE_AA)
            if i % 11 == 0:
                cv2.polylines(core, [pts], False, 255, 1, cv2.LINE_AA)
        lf = layer.astype(np.float32)
        g1 = self._blur_layer(layer, max(1.0, w * 0.0075))
        g2 = self._blur_layer(layer, max(2.2, w * (0.018 + 0.012 * float(rng.random()))))
        out = out + lf * 0.80 + g1 * 0.88 + g2 * 0.58
        if core.any():
            cg = self._blur_layer(core, max(0.7, w * 0.004))
            out = out + cg[..., None] * 0.30
        vig = np.clip(1.06 - 0.24 * (self._xn ** 2 + self._yn ** 2), 0.62, 1.0)
        return np.clip(out * vig[..., None], 0, 255).astype(np.uint8)

    def _gen_cells(self, s: ScenePlan, t: float, theme: dict) -> np.ndarray:
        """Randomised irregular mosaic of patterned cells."""
        w, h = self.work_w, self.work_h
        neon = [tuple(int(v) for v in c) for c in theme["neon"]]
        light = tuple(int(v) for v in theme["light"])
        ink = tuple(int(v) for v in theme["ink"])
        rng = np.random.default_rng((s.seed * 31337 + 71) & 0xFFFFFFFF)
        cols = 4 + int(rng.integers(0, 4))
        rows = max(3, int(round(cols * float(h) / float(w) * (0.85 + 0.3 * float(rng.random())))))
        gw, gh = cols + 1, rows + 1
        jit = 0.30 + 0.30 * float(rng.random())
        jx = (rng.random((gh, gw), dtype=np.float32) - 0.5) * jit
        jy = (rng.random((gh, gw), dtype=np.float32) - 0.5) * jit
        phx = rng.random((gh, gw), dtype=np.float32) * 6.28
        phy = rng.random((gh, gw), dtype=np.float32) * 6.28
        motif = rng.integers(0, 7, size=(rows, cols))
        ci = rng.integers(0, len(neon), size=(rows, cols))
        ci2 = rng.integers(0, len(neon), size=(rows, cols))
        cph = rng.random((rows, cols), dtype=np.float32) * 6.28
        cspd = 0.35 + rng.random((rows, cols), dtype=np.float32) * 0.7
        cw, ch = w / float(cols), h / float(rows)
        wob = 0.03 + 0.04 * float(rng.random())
        xs = np.empty((gh, gw), np.float32); ys = np.empty((gh, gw), np.float32)
        for r in range(gh):
            for c in range(gw):
                ax = 0.5 if 0 < c < cols else 0.0
                ay = 0.5 if 0 < r < rows else 0.0
                xs[r, c] = (c + ax * (jx[r, c] + wob * math.sin(t * 0.5 + phx[r, c]))) * cw
                ys[r, c] = (r + ay * (jy[r, c] + wob * math.cos(t * 0.46 + phy[r, c]))) * ch
        img = np.empty((h, w, 3), np.uint8)
        img[:] = np.asarray(ink, np.uint8)
        line_t = max(1, w // 620)
        for r in range(rows):
            for c in range(cols):
                quad = np.array([[xs[r, c], ys[r, c]], [xs[r, c + 1], ys[r, c + 1]],
                                 [xs[r + 1, c + 1], ys[r + 1, c + 1]], [xs[r + 1, c], ys[r + 1, c]]], np.int32)
                x0 = max(0, int(quad[:, 0].min()) - 2); x1 = min(w, int(quad[:, 0].max()) + 3)
                y0 = max(0, int(quad[:, 1].min()) - 2); y1 = min(h, int(quad[:, 1].max()) + 3)
                rw_, rh_ = x1 - x0, y1 - y0
                if rw_ < 4 or rh_ < 4:
                    continue
                mask = np.zeros((rh_, rw_), np.uint8)
                q = quad - np.array([x0, y0], np.int32)
                cv2.fillPoly(mask, [q], 255)
                col = neon[int(ci[r, c])]
                col2 = neon[int(ci2[r, c])]
                if col2 == col:
                    col2 = neon[(int(ci[r, c]) + 1) % len(neon)]
                tile = np.empty((rh_, rw_, 3), np.uint8)
                tile[:] = col
                mm = int(motif[r, c])
                ph = float(cph[r, c] + t * cspd[r, c])
                rr = min(rw_, rh_) * 0.42
                cx_, cy_ = rw_ * 0.5, rh_ * 0.5
                if mm == 0:
                    for k_ in range(1, 4):
                        rad = int(rr * (0.30 + 0.24 * k_) + rr * 0.05 * math.sin(ph + k_))
                        if rad > 1:
                            cv2.circle(tile, (int(cx_), int(cy_)), rad, col2, max(2, int(rr * 0.17)), cv2.LINE_AA)
                    cv2.circle(tile, (int(cx_), int(cy_)), max(1, int(rr * 0.16)), light, -1, cv2.LINE_AA)
                elif mm == 1:
                    yy_, xx_ = np.mgrid[0:rh_, 0:rw_].astype(np.float32)
                    stripe = np.sin((xx_ * 0.75 + yy_) * (math.tau / max(8.0, rr * 0.62)) + ph * 1.5) > 0.0
                    tile[stripe] = col2
                elif mm == 2:
                    for gy_ in range(3):
                        for gx_ in range(3):
                            rad = int(rr * 0.20 * (0.7 + 0.4 * math.sin(ph + gx_ * 0.9 + gy_ * 1.3)))
                            if rad > 0:
                                cv2.circle(tile, (int(rw_ * (0.2 + 0.3 * gx_)), int(rh_ * (0.2 + 0.3 * gy_))), max(1, rad),
                                           col2 if (gx_ + gy_) % 2 == 0 else light, -1, cv2.LINE_AA)
                elif mm == 3:
                    for k_ in range(3):
                        rad = int(rr * (0.55 + 0.32 * k_) + rr * 0.06 * math.sin(ph + k_ * 1.1))
                        cv2.circle(tile, (0, rh_), rad, col2, max(2, int(rr * 0.15)), cv2.LINE_AA)
                    cv2.circle(tile, (rw_, 0), max(1, int(rr * 0.22)), light, -1, cv2.LINE_AA)
                elif mm == 4:
                    block = max(4, int(min(rw_, rh_) / 4))
                    yy_, xx_ = np.mgrid[0:rh_, 0:rw_]
                    shift = int(t * 0.6 + cph[r, c]) % 2
                    chk = ((xx_ // block + yy_ // block + shift) % 2) == 0
                    tile[chk] = col2
                elif mm == 5:
                    xs_ = np.arange(rw_, dtype=np.float32)
                    for k_ in range(4):
                        yl = rh_ * (0.18 + 0.21 * k_) + rr * 0.22 * np.sin(xs_ / rw_ * math.tau * 1.5 + ph + k_ * 0.8)
                        pts_ = np.column_stack((xs_, yl)).astype(np.int32).reshape((-1, 1, 2))
                        cv2.polylines(tile, [pts_], False, col2, max(2, int(rr * 0.15)), cv2.LINE_AA)
                else:
                    pts_ = []
                    for k_ in range(3):
                        a = ph * 0.4 + k_ * math.tau / 3
                        pts_.append((int(cx_ + math.cos(a) * rr * 1.15), int(cy_ + math.sin(a) * rr * 1.15)))
                    cv2.fillPoly(tile, [np.array(pts_, np.int32).reshape((-1, 1, 2))], col2, cv2.LINE_AA)
                    cv2.circle(tile, (int(cx_), int(cy_)), max(1, int(rr * 0.2)), light, -1, cv2.LINE_AA)
                target = img[y0:y1, x0:x1]
                m3 = mask.astype(bool)[..., None]
                target[:] = np.where(m3, tile, target)
                cv2.polylines(img, [quad.reshape((-1, 1, 2))], True, ink, line_t, cv2.LINE_AA)
        return img

    def _gen_orbs(self, s: ScenePlan, t: float, theme: dict) -> np.ndarray:
        """Glowing orbs, rings and bokeh over a soft colour-cloud field."""
        w, h = self.work_w, self.work_h
        neon = [np.asarray(c, np.float32) for c in theme["neon"]]
        rng = np.random.default_rng((s.seed * 1597 + 13) & 0xFFFFFFFF)
        out = np.empty((h, w, 3), np.float32)
        out[:] = np.asarray(theme["base"], np.float32)
        for i in range(3):
            gx = float(rng.random()); gy = float(rng.random()); gr = 0.3 + 0.35 * float(rng.random())
            sp = 0.04 + 0.08 * float(rng.random()); ph = float(rng.random()) * 6.28
            cx = gx + 0.07 * math.sin(t * sp + ph); cy = gy + 0.06 * math.cos(t * sp * 0.8 + ph)
            g = np.exp(-(((self._u - cx) / gr) ** 2 + ((self._v - cy) / gr) ** 2) * 1.9)
            col = neon[int(rng.integers(0, len(neon)))]
            out = out + g[..., None] * np.asarray(theme["ink"], np.float32) * 1.2 + g[..., None] ** 2 * col * 0.35
        n_orbs = 2 + int(rng.integers(0, 5))
        for i in range(n_orbs):
            cx = (0.15 + 0.7 * float(rng.random())) * w
            cy = (0.15 + 0.6 * float(rng.random())) * h
            rad = min(w, h) * (0.05 + 0.15 * float(rng.random()))
            col = neon[int(rng.integers(0, len(neon)))]
            drift = float(rng.random()) * 6.28
            sp = 0.12 + 0.25 * float(rng.random())
            cx_t = cx + rad * 0.5 * math.sin(t * sp + drift)
            cy_t = cy + rad * 0.4 * math.cos(t * sp * 0.8 + drift)
            glossy = bool(rng.random() < 0.45)
            self._gen_orb(out, cx_t, cy_t, rad, col, theme["light"], t, drift, glossy)
            if float(rng.random()) < 0.5:
                self._gen_ring(out, cx_t, cy_t, rad * (1.9 + 0.7 * float(rng.random())), col, t, drift)
        n_dots = 25 + int(rng.integers(0, 55))
        for i in range(n_dots):
            x0 = float(rng.random()); y0 = float(rng.random())
            vx = (float(rng.random()) - 0.5) * 0.35; vy = (float(rng.random()) - 0.5) * 0.25
            size = min(w, h) * (0.004 + 0.016 * float(rng.random()) ** 2)
            col = neon[int(rng.integers(0, len(neon)))]
            px = ((x0 + vx * t * 0.1) % 1.0) * w
            py = ((y0 + vy * t * 0.1) % 1.0) * h
            tw = 0.5 + 0.5 * math.sin(t * (0.6 + 1.0 * float(rng.random())) + i)
            self._gen_glow_dot(out, px, py, size, col, 0.25 + 0.5 * tw * float(rng.random()))
        vig = np.clip(1.05 - 0.22 * (self._xn ** 2 + self._yn ** 2), 0.62, 1.0)
        return np.clip(out * vig[..., None], 0, 255).astype(np.uint8)

    def _gen_accent(self, frame_u8: np.ndarray, s: ScenePlan, theme: dict, kind: int, t: float) -> np.ndarray:
        """Additive light accents over a finished generative frame."""
        neon = [np.asarray(c, np.float32) for c in theme["neon"]]
        rng = np.random.default_rng((s.seed * 7919 + 101 + kind) & 0xFFFFFFFF)
        arr = frame_u8.astype(np.float32)
        w, h = self.work_w, self.work_h
        if kind == 0:
            for i in range(18 + int(rng.integers(0, 30))):
                x0 = float(rng.random()); y0 = float(rng.random())
                vx = (float(rng.random()) - 0.5) * 0.3; vy = -0.05 - 0.25 * float(rng.random())
                size = min(w, h) * (0.003 + 0.014 * float(rng.random()) ** 2)
                col = neon[int(rng.integers(0, len(neon)))]
                px = ((x0 + vx * t * 0.12) % 1.0) * w
                py = ((y0 + vy * t * 0.12) % 1.0) * h
                tw = 0.5 + 0.5 * math.sin(t * (0.5 + 1.2 * float(rng.random())) + i)
                self._gen_glow_dot(arr, px, py, size, col, 0.22 + 0.45 * tw)
        elif kind == 1:
            n_sp = 1 + int(rng.integers(0, 3))
            for i in range(n_sp):
                cx = (0.2 + 0.6 * float(rng.random())) * w
                cy = (0.2 + 0.6 * float(rng.random())) * h
                rad = min(w, h) * (0.03 + 0.07 * float(rng.random()))
                col = neon[int(rng.integers(0, len(neon)))]
                dr = float(rng.random()) * 6.28
                cx_t = cx + rad * math.sin(t * 0.3 + dr)
                cy_t = cy + rad * math.cos(t * 0.26 + dr)
                self._gen_orb(arr, cx_t, cy_t, rad, col, theme["light"], t, dr, True)
        else:
            n_pts = 8 + int(rng.integers(0, 6))
            pts = []
            for i in range(n_pts):
                px = float(rng.random()) * w * 0.92 + w * 0.04
                py = float(rng.random()) * h * 0.88 + h * 0.04
                px += 0.02 * w * math.sin(t * 0.4 + i * 1.7)
                py += 0.02 * h * math.cos(t * 0.35 + i * 1.3)
                pts.append((px, py))
                col = neon[i % len(neon)]
                r = min(w, h) * (0.004 + 0.008 * float(rng.random()))
                self._gen_glow_dot(arr, px, py, r, col, 0.45 + 0.3 * math.sin(t * 0.9 + i))
            layer = np.zeros((h, w, 3), np.uint8)
            for i in range(n_pts - 1):
                col = tuple(int(v) for v in (neon[i % len(neon)] * 0.75))
                cv2.line(layer, (int(pts[i][0]), int(pts[i][1])), (int(pts[i + 1][0]), int(pts[i + 1][1])),
                         col, max(1, w // 700), cv2.LINE_AA)
            g = self._blur_layer(layer, max(1.0, w * 0.006))
            lf = layer.astype(np.float32)
            arr = arr + lf * 0.55 + g * 0.8
        return np.clip(arr, 0, 255).astype(np.uint8)

    def _style_generative(self, s: ScenePlan, t: float) -> np.ndarray:
        """One-of-a-kind generated artwork per scene: synthesised palette,
        randomised painting algorithm, random light accents."""
        rng = np.random.default_rng((s.seed * 0x9E3779B1 + 5) & 0xFFFFFFFF)
        theme = self._gen_palette(s.seed)
        # one shuffled order of the 4 art families per video: every video cycles
        # through all families, no two adjacent scenes repeat one.
        order = np.random.default_rng((int(getattr(s, "plan_seed", 0)) ^ 0x5EED) & 0xFFFFFFFF).permutation(4)
        primary = int(order[int(s.index) % 4])
        accent = int(rng.integers(0, 4))
        if primary == 0:
            frame = self._gen_paint(s, t, theme)
        elif primary == 1:
            frame = self._gen_flow(s, t, theme)
        elif primary == 2:
            frame = self._gen_cells(s, t, theme)
        else:
            frame = self._gen_orbs(s, t, theme)
        if accent != 3:
            frame = self._gen_accent(frame, s, theme, accent, t)
        return frame

    def _cache_path(self, plan: BackgroundPlan, preset: str, crf: int) -> Path | None:
        if self.cache_dir is None:
            return None
        key = hashlib.sha256(json.dumps({
            "version": ENGINE_VERSION, "text": plan.text, "duration": round(plan.duration, 3),
            "width": plan.width, "height": plan.height, "fps": plan.fps, "seed": plan.seed,
            "scenes": [(s.style, s.palette, s.seed, round(s.duration, 3)) for s in plan.scenes],
            "transition_seconds": plan.transition_seconds,
            "scale": self.render_scale, "preset": preset, "crf": int(crf),
        }, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.mp4"

    def _store_cache(self, source: Path, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd,name=tempfile.mkstemp(prefix=".cache-",suffix=".mp4",dir=str(dest.parent)); os.close(fd)
        tmp=Path(name)
        try:
            shutil.copyfile(source,tmp)
            os.replace(tmp,dest)
        finally:
            tmp.unlink(missing_ok=True)

    def _prune_cache(self) -> None:
        if self.cache_dir is None or not self.cache_dir.exists():
            return
        now=time.time(); files=sorted(self.cache_dir.glob("*.mp4"),key=lambda p:p.stat().st_mtime)
        total=0; keep=[]
        for p in files:
            try:
                if now-p.stat().st_mtime > self.cache_max_age_days*86400:
                    p.unlink(missing_ok=True)
                else:
                    keep.append(p); total+=p.stat().st_size
            except OSError:
                continue
        for p in keep:
            if total <= self.cache_max_bytes: break
            try: total-=p.stat().st_size; p.unlink(missing_ok=True)
            except OSError: pass

    @staticmethod
    def _probe_video(path: Path) -> bool:
        try:
            cmd=["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=codec_name,width,height","-show_entries","format=duration","-of","json",str(path)]
            data=json.loads(subprocess.check_output(cmd,stderr=subprocess.DEVNULL,text=True,timeout=15))
            streams=data.get("streams") or []
            return bool(streams and int(streams[0].get("width",0))>0 and int(streams[0].get("height",0))>0 and float((data.get("format") or {}).get("duration",0))>0)
        except Exception:
            return False


def analyze_script(text: str, duration: float, *, seed: int = 0, width: int = 1080, height: int = 1920, fps: int = 30, transition_seconds: float = 0.65) -> dict:
    """Public JSON-friendly script analysis helper."""
    return build_plan(text,duration,width=width,height=height,fps=fps,seed=seed,transition_seconds=transition_seconds).to_dict()

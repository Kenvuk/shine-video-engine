"""Procedural background engine tests (renders tiny frames, no ffmpeg needed)."""
from __future__ import annotations

import numpy as np
import pytest

from background_engine import STYLE_NAMES, BackgroundEngine


def test_style_names_present():
    assert isinstance(STYLE_NAMES, tuple)
    assert len(STYLE_NAMES) >= 5


def test_engine_rejects_invalid_geometry():
    with pytest.raises(ValueError):
        BackgroundEngine(width=63, height=100)
    with pytest.raises(ValueError):
        BackgroundEngine(width=100, height=100, fps=0)


def test_plan_has_scenes():
    eng = BackgroundEngine(width=96, height=128, fps=10, seed=7)
    plan = eng.plan("the quick brown fox jumps over the lazy dog", 2.0)
    assert plan.duration == pytest.approx(2.0, abs=0.6)
    assert len(plan.scenes) >= 1


def test_forced_style_validated():
    eng = BackgroundEngine(width=96, height=128, fps=10)
    style = STYLE_NAMES[0]
    plan = eng.plan("hello world", 1.5, style=style)
    assert len(plan.scenes) >= 1
    with pytest.raises(ValueError):
        eng.plan("hello", 1.0, style="not-a-real-style")


def test_frame_at_returns_rgb_uint8():
    eng = BackgroundEngine(width=96, height=128, fps=10, seed=3)
    plan = eng.plan("SHINE video engine test", 2.0)
    frame = eng.frame_at(plan, 0.5)
    assert isinstance(frame, np.ndarray)
    assert frame.shape == (128, 96, 3)
    assert frame.dtype == np.uint8


def test_render_is_deterministic_for_same_seed():
    a = BackgroundEngine(width=96, height=128, fps=10, seed=42).plan("determinism", 1.0)
    b = BackgroundEngine(width=96, height=128, fps=10, seed=42).plan("determinism", 1.0)
    assert [s.style for s in a.scenes] == [s.style for s in b.scenes]


def test_render_png_writes_file(tmp_path):
    eng = BackgroundEngine(width=96, height=128, fps=10, seed=1)
    out = tmp_path / "frame.png"
    eng.render_png("cover test", 1.0, out)
    assert out.exists() and out.stat().st_size > 0

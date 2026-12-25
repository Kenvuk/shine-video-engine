"""Unit tests for config + pure helpers (no Flask, no I/O)."""
from __future__ import annotations

import pytest


def test_config_defaults(k):
    cfg = k.get_config("shine")
    assert (cfg.width, cfg.height) == (1920, 1080)
    assert cfg.fps == 30
    # base dir defaults to /app/shine_data (override with SHINE_DATA_DIR)
    assert cfg.base_dir.endswith("shine_data") or "SHINE_DATA_DIR" in __import__("os").environ


def test_config_apatheia_distinct(k):
    shine = k.get_config("shine")
    apath = k.get_config("apatheia")
    assert apath is not shine
    assert apath.base_dir != shine.base_dir
    assert "Appatheia" in apath.base_dir or "APATHEIA_DATA_DIR" in __import__("os").environ


def test_config_cached_per_brand(k):
    assert k.get_config("shine") is k.get_config("SHINE")


def test_config_unknown_brand_falls_back_to_shine(k):
    unknown = k.get_config("no-such-brand")
    shine = k.get_config("shine")
    assert isinstance(unknown, type(shine))
    assert unknown.base_dir == shine.base_dir


def test_safe_filename_strips_traversal(k):
    assert k._safe_filename("../../etc/passwd") == "passwd"
    assert k._safe_filename("..\\..\\windows\\system32\\cmd.exe") == "cmd.exe"
    assert k._safe_filename("final.mp4") == "final.mp4"


def test_is_safe_url_public(k):
    assert k._is_safe_url("https://example.com/a.png") is True
    assert k._is_safe_url("http://cdn.example.org/a.jpg") is True


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "http://localhost/x",
    "http://127.0.0.1/x",
    "http://10.1.2.3/x",
    "http://192.168.0.1/x",
    "http://172.20.0.1/x",
    "",
    "javascript:alert(1)",
])
def test_is_safe_url_blocks_internal(k, url):
    assert k._is_safe_url(url) is False


def test_tts_engines_are_lazy(k):
    # Importing the module must not require any TTS model or API key.
    assert isinstance(k.KOKORO_AVAILABLE, bool)
    assert k.RENDER_TIMEOUT >= 600


# ── _resolve_data_path: container paths work bare-metal ────────────────────────

def test_resolve_data_path_maps_container_path_to_base_dir(k, tmp_path):
    from types import SimpleNamespace
    vdir = tmp_path / "voice"
    vdir.mkdir()
    vf = vdir / "v.mp3"
    vf.write_bytes(b"x" * 5000)
    cfg = SimpleNamespace(base_dir=str(tmp_path))
    assert k._resolve_data_path("/app/shine_data/voice/v.mp3", cfg) == str(vf)


def test_resolve_data_path_maps_apatheia_prefix(k, tmp_path):
    from types import SimpleNamespace
    vdir = tmp_path / "voice"
    vdir.mkdir()
    vf = vdir / "v.mp3"
    vf.write_bytes(b"x")
    cfg = SimpleNamespace(base_dir=str(tmp_path))
    assert k._resolve_data_path("/app/Appatheia_data/voice/v.mp3", cfg) == str(vf)


def test_resolve_data_path_relative_under_base_dir(k, tmp_path):
    from types import SimpleNamespace
    vdir = tmp_path / "voice"
    vdir.mkdir()
    vf = vdir / "v.mp3"
    vf.write_bytes(b"x")
    cfg = SimpleNamespace(base_dir=str(tmp_path))
    assert k._resolve_data_path("voice/v.mp3", cfg) == str(vf)


def test_resolve_data_path_passthrough_when_existing_or_missing(k, tmp_path):
    from types import SimpleNamespace
    vf = tmp_path / "keep.mp3"
    vf.write_bytes(b"x")
    cfg = SimpleNamespace(base_dir=str(tmp_path))
    assert k._resolve_data_path(str(vf), cfg) == str(vf)          # exists → unchanged
    assert k._resolve_data_path("/nope/missing.mp3", cfg) == "/nope/missing.mp3"
    assert k._resolve_data_path("", cfg) == ""

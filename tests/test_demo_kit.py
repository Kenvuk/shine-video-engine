"""The bundled demo kit must be self-consistent: payload → files → accepted by the route."""
from __future__ import annotations

import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
KIT = ROOT / "sample_assets"


def test_demo_payload_is_valid_json():
    payload = json.loads((KIT / "demo_payload.json").read_text(encoding="utf-8"))
    assert payload["brand"] == "shine"
    assert payload["script"]
    assert payload["voice_path"].startswith("/app/shine_data/")
    assert payload["background_mode"] == "procedural"


def test_demo_payload_assets_exist_in_kit():
    payload = json.loads((KIT / "demo_payload.json").read_text(encoding="utf-8"))
    rel = payload["voice_path"].removeprefix("/app/shine_data/")
    assert (KIT / rel).is_file(), f"missing bundled voice: {rel}"
    assert list((KIT / "backgrounds").glob("*.jpg")), "no sample backgrounds"
    assert list((KIT / "music").glob("*.*")), "no sample music"
    for font in ("Montez.ttf", "Mileast.otf"):
        assert (KIT / "fonts" / font).is_file(), f"missing bundled font: {font}"


def test_demo_payload_style_is_known():
    from background_engine import STYLE_NAMES
    payload = json.loads((KIT / "demo_payload.json").read_text(encoding="utf-8"))
    assert payload["procedural_style"] in STYLE_NAMES


def test_compose_mounts_the_sample_kit():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "./sample_assets:/app/shine_data" in compose
    assert "${PORT:-5000}:5000" in compose


def test_compose_defaults_to_prebuilt_ghcr_image():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ghcr.io/kenvuk/shine-video-engine:latest" in compose
    assert "build: ." in compose  # local source build stays available


def test_publish_workflow_builds_both_arches():
    wf = (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")
    assert "linux/amd64,linux/arm64" in wf
    assert "ghcr.io/kenvuk/shine-video-engine" in wf
    assert "smoke-pull" in wf

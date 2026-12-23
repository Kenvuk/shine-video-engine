"""Sample kit integrity: credits coverage, payload references, clip specs, tracked files."""
from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
KIT = ROOT / "sample_assets"
CREDITS = (KIT / "CREDITS.md").read_text(encoding="utf-8")
PAYLOADS = ["demo_payload.json", "demo_payload_clips.json"]
SKIP_DIRS = {"final", "cache", "__pycache__"}


def _kit_files() -> list[pathlib.Path]:
    out = []
    for p in sorted(KIT.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(KIT)
        if rel.parts[0] in SKIP_DIRS or rel.name in ("CREDITS.md", ".DS_Store"):
            continue
        out.append(rel)
    return out


def _ffprobe(path: pathlib.Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate,codec_name",
         "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_every_kit_file_is_listed_in_credits():
    missing = []
    files = _kit_files()
    assert len(files) >= 20, f"expected the expanded kit, found {len(files)} files"
    for rel in files:
        name = rel.name
        if name not in CREDITS:
            missing.append(str(rel))
    assert not missing, f"files missing from sample_assets/CREDITS.md: {missing}"


# ── payload references ───────────────────────────────────────────────────────

@pytest.mark.parametrize("payload_name", PAYLOADS)
def test_payload_is_valid_and_references_existing_assets(payload_name):
    payload = json.loads((KIT / payload_name).read_text(encoding="utf-8"))
    assert payload["brand"] == "shine"
    assert payload["script"]
    assert payload["voice_path"].startswith("/app/shine_data/")
    rel = payload["voice_path"].removeprefix("/app/shine_data/")
    assert (KIT / rel).is_file(), f"{payload_name}: missing voice {rel}"
    mode = payload["background_mode"]
    assert mode in ("procedural", "clips")
    if mode == "clips":
        clips = list((KIT / "clips" / "raw").glob("*.mp4"))
        assert len(clips) >= 2, "clips payload needs bundled clips"


def test_bundled_clips_payload_uses_bundled_clips():
    payload = json.loads((KIT / "demo_payload_clips.json").read_text(encoding="utf-8"))
    assert payload["background_mode"] == "clips"
    assert "procedural_style" not in payload or payload.get("procedural_style") in (None, "")


def test_bundled_clips_are_tracked_in_git():
    r = subprocess.run(["git", "ls-files", "sample_assets"], cwd=ROOT, capture_output=True, text=True)
    tracked = set(r.stdout.split())
    clips = [f"sample_assets/clips/raw/{p.name}" for p in sorted((KIT / "clips" / "raw").glob("*.mp4"))]
    assert clips, "no clips found on disk"
    untracked = [c for c in clips if c not in tracked]
    assert not untracked, f"clips not tracked in git (check .gitignore): {untracked}"


# ── asset specs ──────────────────────────────────────────────────────────────

def test_clips_are_vertical_1080x1920_and_short():
    clips = list((KIT / "clips" / "raw").glob("*.mp4"))
    assert len(clips) == 3
    for c in clips:
        info = _ffprobe(c)
        v = info["streams"][0]
        assert (v["width"], v["height"]) == (1080, 1920), f"{c.name}: {v['width']}x{v['height']}"
        assert v["r_frame_rate"] == "30/1", f"{c.name}: rate {v['r_frame_rate']}"
        dur = float(info["format"]["duration"])
        assert 5.0 <= dur <= 8.0, f"{c.name}: duration {dur}"


def test_frames_match_clips():
    clips = {p.stem for p in (KIT / "clips" / "raw").glob("*.mp4")}
    frames = {p.stem for p in (KIT / "frames").glob("*.jpg")}
    assert clips <= frames, f"missing poster frames for: {clips - frames}"


def test_backgrounds_and_music_counts():
    assert len(list((KIT / "backgrounds").glob("*.jpg"))) == 7
    assert len(list((KIT / "music").glob("*.mp3"))) == 3

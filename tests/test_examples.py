"""Every examples/<slug>/ must be complete and its payload valid per scripts/validate_examples.py."""
from __future__ import annotations

import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"

_spec = importlib.util.spec_from_file_location("validate_examples", ROOT / "scripts" / "validate_examples.py")
assert _spec and _spec.loader
ve = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ve)

SLUGS = sorted(p.name for p in EXAMPLES.iterdir() if p.is_dir() and (p / "script.json").exists())


def test_twelve_examples_present():
    assert len(SLUGS) == 12, SLUGS
    assert "hero" in SLUGS


def test_every_example_is_complete():
    for slug in SLUGS:
        d = EXAMPLES / slug
        for f in ("script.json", "output.mp4", "README.md", "meta.json"):
            p = d / f
            assert p.is_file() and p.stat().st_size > 0, f"{slug}: missing/empty {f}"
        assert (d / "output.mp4").stat().st_size <= 2 * 1024 * 1024, f"{slug}: output.mp4 > 2 MB"


def test_every_script_json_validates_against_schema():
    for p in sorted(EXAMPLES.glob("*/script.json")):
        errs = ve.check(p)
        assert not errs, f"{p.relative_to(ROOT)}: {errs}"


def test_presets_validate():
    presets = sorted((EXAMPLES / "presets").glob("*.json"))
    assert len(presets) == 5
    for p in presets:
        assert not ve.check(p), f"{p.name}: {ve.check(p)}"


def test_meta_has_required_fields():
    required = {"slug", "title", "duration_sec", "render_time_sec", "render_bytes_native",
                "committed_bytes", "output_note", "hardware", "engine_commit",
                "voice_source", "caption_preset", "background_preset"}
    for slug in SLUGS:
        meta = json.loads((EXAMPLES / slug / "meta.json").read_text())
        missing = required - set(meta)
        assert not missing, f"{slug}: meta missing {missing}"
        assert meta["slug"] == slug
        assert meta["committed_bytes"] == (EXAMPLES / slug / "output.mp4").stat().st_size, slug
        assert "re-encoded" in meta["output_note"].lower()

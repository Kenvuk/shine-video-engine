"""Files referenced by the README must exist in the repo (catches .gitignore accidents)."""
from __future__ import annotations

import re
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")

LOCAL_REFS = re.findall(r"\]\(([^)#:]+)\)|\bsrc=\"([^\"]+)\"", README)


def _refs():
    out = []
    for a, b in LOCAL_REFS:
        p = (a or b).strip()
        if p.startswith("http") or p.startswith("mailto:"):
            continue
        out.append(p)
    return out


def test_readme_local_links_exist():
    missing = [p for p in _refs() if not (ROOT / p).exists()]
    assert not missing, f"README references missing files: {missing}"


def test_readme_media_present_in_git_index():
    """The media the README embeds must be tracked (not just present on the author's disk)."""
    import subprocess
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    for name in ("docs/cover.png", "docs/demo.gif", "docs/demo.mp4"):
        assert name in tracked, f"{name} is not tracked by git"

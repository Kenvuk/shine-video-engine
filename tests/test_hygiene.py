"""Repository hygiene: no credentials or personal endpoints in tracked source."""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCES = [ROOT / "k.py", ROOT / "background_engine.py", ROOT / "shorts_v8.py"]

PATTERNS = {
    "google api key": r"AIza[0-9A-Za-z_\-]{30,}",
    "gemini AQ key": r"AQ\.Ab[0-9A-Za-z_\-]{20,}",
    "openai key": r"sk-[0-9A-Za-z_\-]{20,}",
    "github classic token": r"ghp_[0-9A-Za-z]{20,}",
    "github fine-grained token": r"github_pat_[0-9A-Za-z_]{20,}",
    "slack token": r"xox[baprs]-[0-9A-Za-z\-]{10,}",
    "private key block": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
}


def test_no_hardcoded_credentials():
    hits = []
    for src in SOURCES:
        text = src.read_text(encoding="utf-8", errors="ignore")
        for name, pat in PATTERNS.items():
            for m in re.finditer(pat, text):
                hits.append(f"{src.name}: {name} at offset {m.start()}")
    assert not hits, "hardcoded credentials found:\n" + "\n".join(hits)


def test_api_keys_come_from_environment():
    text = (ROOT / "k.py").read_text(encoding="utf-8")
    assert 'os.environ.get("GEMINI_API_KEY"' in text
    assert 'os.environ.get("FISH_API_KEY"' in text

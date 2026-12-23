"""Shared pytest fixtures: load the engine module and a Flask test client."""
from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def k():
    """Import k.py once for the whole test session."""
    spec = importlib.util.spec_from_file_location("shine_k", ROOT / "k.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shine_k"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def client(k):
    k.app.config.update(TESTING=True)
    return k.app.test_client()

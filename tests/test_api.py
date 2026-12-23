"""HTTP API contract tests — these hit the Flask app in-process (no render, no TTS)."""
from __future__ import annotations

import pytest


# ── health & liveness ────────────────────────────────────────────────────────

def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert body["server"] == "merged_server"
    assert "features" in body and "tts_engines" in body["features"]
    assert "shine" in body["configs"]


def test_ping(client):
    r = client.get("/ping")
    assert r.status_code == 200
    assert r.get_json() == {"ok": True}


def test_unknown_route_404(client):
    assert client.get("/definitely-not-a-route").status_code == 404


# ── status & dashboards ──────────────────────────────────────────────────────

def test_render_status_shape(client):
    r = client.get("/render_status")
    assert r.status_code == 200
    body = r.get_json()
    assert "percent_complete" in body
    assert "progress_bar" in body
    # progress bar is 20 cells wide: 20 glyphs + space + "NN.N%"
    assert len(body["progress_bar"]) == 27


@pytest.mark.parametrize("path", ["/status", "/video_status", "/render_status"])
def test_status_aliases(client, path):
    assert client.get(path).status_code == 200


@pytest.mark.parametrize("brand", ["shine", "apatheia"])
def test_status_dashboard(client, brand):
    r = client.get(f"/status_dashboard?brand={brand}")
    assert r.status_code == 200
    assert b"<html" in r.data.lower() or b"<!doctype" in r.data.lower()


def test_api_status_and_recent_renders(client):
    assert client.get("/api/status").status_code == 200
    r = client.get("/api/recent_renders")
    assert r.status_code == 200
    assert "renders" in r.get_json() or isinstance(r.get_json(), (list, dict))


def test_api_logs(client):
    assert client.get("/api/logs").status_code == 200


# ── async job bookkeeping ────────────────────────────────────────────────────

def test_async_status_list(client):
    r = client.get("/async_status")
    assert r.status_code == 200
    body = r.get_json()
    assert body["count"] == len(body["jobs"])


def test_async_status_missing_job(client):
    r = client.get("/async_status/does-not-exist")
    assert r.status_code == 404
    assert r.get_json()["success"] is False


# ── stop_render with nothing running ─────────────────────────────────────────

def test_stop_render_when_idle(client):
    r = client.post("/stop_render")
    assert r.status_code == 200
    assert r.get_json()["success"] is False


# ── validation: bad input never starts a render ──────────────────────────────

def test_generate_voice_requires_text(client):
    r = client.post("/generate_voice", json={})
    assert r.status_code == 400
    assert r.get_json()["success"] is False


def test_generate_voice_rejects_blank_text(client):
    r = client.post("/generate_voice", json={"text": "   "})
    assert r.status_code == 400


@pytest.mark.parametrize("path", ["/create_video", "/create_video_ultra_premium"])
def test_create_video_needs_body(client, path):
    r = client.post(path, json={})
    assert r.status_code == 400
    assert r.get_json()["success"] is False


def test_save_image_from_url_requires_url(client):
    r = client.post("/save_image_from_url", json={})
    assert r.status_code == 400


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "http://localhost/x.png",
    "http://127.0.0.1/x.png",
    "http://10.0.0.5/x.png",
    "http://192.168.1.10/x.png",
    "http://172.16.0.1/x.png",
    "ftp://example.com/x.png",
    "not a url",
])
def test_save_image_from_url_blocks_unsafe(client, url):
    r = client.post("/save_image_from_url", json={"url": url})
    assert r.status_code == 400
    assert "not allowed" in r.get_json()["error"].lower()


def test_upload_video_requires_path(client):
    r = client.post("/upload_video", json={})
    assert r.status_code == 400


def test_get_random_images_shape(client):
    r = client.get("/get_random_images")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True
    assert isinstance(body["count"], int)


@pytest.mark.parametrize("name", ["does-not-exist.mp4", "../k.py", "..%2F..%2Fetc%2Fpasswd"])
def test_serve_video_missing_or_traversal(client, name):
    r = client.get(f"/serve_video/{name}")
    assert r.status_code in (404, 308)
    if r.status_code == 404:
        assert b"root:" not in r.data

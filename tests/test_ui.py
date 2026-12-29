import k

def test_ui_route_serves_html():
    client = k.app.test_client()
    resp = client.get("/ui")
    assert resp.status_code == 200
    assert b"SHINE" in resp.data
    assert b"/api/status" in resp.data
    assert b"/api/recent_renders" in resp.data
    assert b"/render_status" in resp.data
    assert b"/serve_video/" in resp.data

def test_status_dashboard_still_works():
    client = k.app.test_client()
    resp = client.get("/status_dashboard")
    assert resp.status_code == 200
    
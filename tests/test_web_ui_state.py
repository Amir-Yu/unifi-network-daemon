import pytest
from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.web_host import auth, build_host


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path)
    return TestClient(create_app(host, autostart=False))


def test_routes_require_auth(client):
    assert client.put("/ui/view/clients", json={}).status_code == 401
    assert client.put("/ui/tab", json={"tab": "x"}).status_code == 401
    assert client.post("/ui/pins", json={"ref": "a"}).status_code == 401


def test_view_roundtrip_json_lists(client):
    r = client.put(
        "/ui/view/clients",
        headers=auth(),
        json={"sort": "ip", "collapsed": ["a", "b"], "columns": ["ip"]},
    )
    assert r.status_code == 200
    assert r.json()["collapsed"] == ["a", "b"] and r.json()["sort"] == "ip"
    again = client.put("/ui/view/clients", headers=auth(), json={})
    assert again.json()["columns"] == ["ip"]


def test_view_form_body(client):
    r = client.put("/ui/view/blocked", headers=auth(), data={"dir": "asc"})
    assert r.status_code == 200 and r.json()["dir"] == "asc"


def test_view_errors(client):
    assert client.put("/ui/view/nope", headers=auth(), json={}).status_code == 404
    bad = client.put("/ui/view/clients", headers=auth(), json={"sort": 5})
    assert bad.status_code == 400


def test_tab_roundtrip_and_rendered(client):
    ok = client.put("/ui/tab", headers=auth(), json={"tab": "settings"})
    assert ok.status_code == 200
    page = client.get("/", headers=auth())
    assert 'data-active-tab="settings"' in page.text
    assert "/static/dashboard.js" in page.text
    assert client.put("/ui/tab", headers=auth(), json={"tab": ""}).status_code == 400
    assert client.put("/ui/tab", headers=auth(), json={}).status_code == 400


def test_pins_toggle(client):
    r = client.post("/ui/pins", headers=auth(), json={"ref": "rule:a"})
    assert r.json() == {"pinned": True}
    r = client.post("/ui/pins", headers=auth(), json={"ref": "rule:a"})
    assert r.json() == {"pinned": False}
    assert client.post("/ui/pins", headers=auth(), json={}).status_code == 400


def test_dashboard_js_served_and_inline_script_gone(client):
    js = client.get("/static/dashboard.js")
    assert js.status_code == 200
    for needle in ("document.hidden", ".htmx-request", "/ui/tab", "activeTab"):
        assert needle in js.text
    page = client.get("/", headers=auth()).text
    assert "htmx.process" not in page

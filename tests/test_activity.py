"""Global Activity tab: merged, filterable log."""

import pytest
from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.web_host import auth, build_host

ROWS = [{"mac": "aa:bb:cc:dd:ee:01", "name": "Alex Phone"}]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, rows=ROWS)
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def log(client, **entry):
    client.host.state.add_log({"ts": "t", "message": "", **entry})


def panel(client, **view):
    if view:
        assert client.put("/ui/view/activity", json=view).status_code == 200
    return client.get("/partials/activity").text


def test_activity_uses_human_labels(client):
    log(client, verb="block", ext="iphone-guard", mac="aa:bb:cc:dd:ee:01")
    html = panel(client)
    assert "Blocked by iPhone Guard" in html
    assert "Alex Phone" in html and "aa:bb:cc:dd:ee:01" in html


def test_activity_filters_by_extension_and_device(client):
    log(client, verb="block", ext="iphone-guard", mac="aa:bb:cc:dd:ee:01", message="m1")
    log(client, verb="kick", ext="rules", mac="cc:dd:ee:ff:00:12", message="m2")
    log(
        client,
        verb="manual_block",
        ext="clients",
        mac="cc:dd:ee:ff:00:12",
        message="m3",
    )
    html = panel(client, ext="rules")
    assert "m2" in html and "m1" not in html and "m3" not in html
    html = panel(client, ext="manual")
    assert "m3" in html and "m1" not in html and "m2" not in html
    html = panel(client, ext="", device="ALEX")
    assert "m1" in html and "m2" not in html
    html = panel(client, device="DD:EE:FF:00")
    assert "m2" in html and "m3" in html and "m1" not in html


def test_limit_applies_after_filtering(client):
    log(client, verb="block", ext="rules", mac="aa:bb:cc:dd:ee:01", message="old-match")
    for i in range(210):
        log(
            client, verb="kick", ext="clients", mac="cc:dd:ee:ff:00:12", message=f"n{i}"
        )
    assert "old-match" not in panel(client)
    assert "old-match" in panel(client, ext="rules")


def test_activity_filter_persists(client):
    html = panel(client, ext="rules", device="xy")
    assert 'value="xy"' in html
    assert '<option value="rules" selected>' in html
    assert client.host.state.ui["views"]["activity"]["ext"] == "rules"


def test_unknown_ext_does_not_crash(client):
    log(client, verb="block", ext="gone-ext")
    log(client, verb="weird_verb", ext="gone-ext")
    log(client, verb="kick")
    html = panel(client)
    assert "Blocked by gone-ext" in html and "Weird verb" in html
    assert "—" in html


def test_empty_state_and_auth(client):
    assert "No activity" in panel(client, device="nobody")
    r = client.get("/partials/activity", headers={"Authorization": ""})
    assert r.status_code == 401

"""Cross-site form posts are refused: the browser caches Basic credentials, and
a plain cross-site <form method=post> needs no preflight."""

import pytest
from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.test_web_ext_routes import Alpha, _ext_dir
from tests.web_host import auth, build_host

CROSS = {"Sec-Fetch-Site": "cross-site"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, extensions=[_ext_dir(tmp_path, Alpha(), "A")])
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


@pytest.mark.parametrize(
    "method,url,data",
    [
        ("post", "/x/alpha/cmd/echo", {"mac": "aa"}),
        ("put", "/x/alpha/settings", {"key": "limit", "value": "4"}),
        ("put", "/ext/alpha/enabled", {"enabled": "false"}),
        ("post", "/ui/pins", {"ref": "rules/x"}),
        ("put", "/ui/tab", {"tab": "alpha"}),
        ("put", "/ui/view/blocked", {"dir": "asc"}),
    ],
)
def test_cross_site_form_post_is_refused(client, method, url, data):
    r = getattr(client, method)(url, data=data, headers=CROSS)
    assert r.status_code == 403
    assert client.host.state.ext_setting("alpha", "limit") is None
    assert client.host.state.ext_enabled("alpha") is True


@pytest.mark.parametrize("site", ["cross-site", "same-site", "none"])
def test_form_post_refused_unless_same_origin(client, site):
    r = client.post(
        "/x/alpha/cmd/echo", data={"mac": "aa"}, headers={"Sec-Fetch-Site": site}
    )
    assert r.status_code == 403


def test_same_origin_form_post_works(client):
    r = client.post(
        "/x/alpha/cmd/echo",
        data={"mac": "aa"},
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    assert r.status_code == 200 and r.json() == {"got": {"mac": "aa"}}


def test_form_post_without_fetch_metadata_works(client):
    """Old browsers and scripts send no Sec-Fetch-Site; they stay allowed."""
    r = client.post("/x/alpha/cmd/echo", data={"mac": "aa"})
    assert r.status_code == 200


def test_htmx_form_post_works_even_when_marked_cross_site(client):
    r = client.post(
        "/x/alpha/cmd/echo", data={"mac": "aa"}, headers={**CROSS, "HX-Request": "true"}
    )
    assert r.status_code == 200 and r.json() == {"got": {"mac": "aa"}}


def test_json_post_still_works(client):
    r = client.post("/x/alpha/cmd/echo", json={"mac": "aa"}, headers=CROSS)
    assert r.status_code == 200 and r.json() == {"got": {"mac": "aa"}}

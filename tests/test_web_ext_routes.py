"""The generic /x/{ext}/... routes, tested against fake extensions."""

import pytest
from fastapi.testclient import TestClient

from app.extensions.base import Extension, Field
from app.state import State
from app.web.app import create_app
from tests.web_host import auth, build_host


class Alpha(Extension):
    id = "alpha"
    name = "Alpha"
    order = 1
    tab_template = "alpha/tab.html"
    settings = [Field("limit", "number", "Limit", min=0)]

    def tab_context(self, host, args):
        return {"q": args.get("q", "")}

    def handle(self, host, command, payload):
        if command == "boom":
            raise ValueError("bad payload")
        if command == "echo":
            return host.mutate(lambda: {"got": payload})
        return super().handle(host, command, payload)


class Beta(Extension):
    id = "beta"
    name = "Beta"
    order = 2
    tab_template = "beta/tab.html"


class Hidden(Extension):  # no tab: contributes columns/ticks only
    id = "hidden"
    name = "Hidden"
    order = 3


class Core(Extension):
    id = "core-x"
    name = "Core X"
    core = True
    order = 0


def _ext_dir(tmp_path, ext, tab_text, css=None):
    root = tmp_path / ext.id
    (root / "templates").mkdir(parents=True)
    (root / "templates" / "tab.html").write_text(tab_text)
    if css:
        (root / "static").mkdir()
        (root / "static" / "ext.css").write_text(css)
    ext.template_dir = root / "templates"
    return ext


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    exts = [
        _ext_dir(tmp_path, Alpha(), "ALPHA-TAB {{ ext.name }} q={{ q }}", css="p{}"),
        _ext_dir(tmp_path, Beta(), "BETA-TAB"),
        Hidden(),
        Core(),
    ]
    host = build_host(tmp_path, extensions=exts)
    host.state.set_ext_enabled("beta", False)
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def test_tab_route_renders_extension_template(client):
    r = client.get("/x/alpha/tab?q=hi")
    assert r.status_code == 200
    assert "ALPHA-TAB Alpha q=hi" in r.text


def test_tab_route_404_when_disabled(client):
    assert client.get("/x/beta/tab").status_code == 404
    assert client.get("/x/nope/tab").status_code == 404
    assert client.get("/x/hidden/tab").status_code == 404  # no tab template


def test_cmd_route_maps_errors(client):
    r = client.post("/x/alpha/cmd/echo", json={"mac": "aa"})
    assert r.status_code == 200 and r.json() == {"got": {"mac": "aa"}}
    assert client.post("/x/alpha/cmd/nope", json={}).status_code == 404
    r = client.post("/x/alpha/cmd/boom", json={})
    assert r.status_code == 400 and r.json() == {"detail": "bad payload"}
    assert client.post("/x/beta/cmd/echo", json={}).status_code == 404


def test_cmd_route_accepts_htmx_form_encoding(client):
    """The tab templates post plain htmx forms, not JSON."""
    r = client.post("/x/alpha/cmd/echo", data={"mac": "aa", "enabled": "false"})
    assert r.json() == {"got": {"mac": "aa", "enabled": "false"}}


def test_settings_route_coerces_and_saves(client):
    r = client.put("/x/alpha/settings", json={"key": "limit", "value": "3"})
    assert r.status_code == 200 and r.json() == {"key": "limit", "value": 3}
    assert State(client.host.state.path).ext_setting("alpha", "limit") == 3


def test_settings_route_accepts_form_encoding(client):
    r = client.put("/x/alpha/settings", data={"key": "limit", "value": "4"})
    assert r.status_code == 200
    assert client.host.state.ext_setting("alpha", "limit") == 4


def test_settings_route_errors(client):
    bad = client.put("/x/alpha/settings", json={"key": "limit", "value": -1})
    assert bad.status_code == 400 and "at least" in bad.json()["detail"]
    assert (
        client.put("/x/alpha/settings", json={"key": "x", "value": 1}).status_code
        == 404
    )
    assert client.put("/x/beta/settings", json={"key": "limit"}).status_code == 404


def test_extension_can_be_switched_off_and_on(client):
    r = client.put("/ext/alpha/enabled", json={"enabled": False})
    assert r.status_code == 200 and r.json() == {"id": "alpha", "enabled": False}
    assert State(client.host.state.path).ext_enabled("alpha") is False
    assert client.get("/x/alpha/tab").status_code == 404
    client.put("/ext/beta/enabled", json={"enabled": True})
    assert client.get("/x/beta/tab").status_code == 200


def test_core_extension_cannot_be_disabled(client):
    r = client.put("/ext/core-x/enabled", json={"enabled": False})
    assert r.status_code == 400
    assert client.put("/ext/nope/enabled", json={"enabled": True}).status_code == 404


def test_mutations_require_auth(client):
    client.headers.pop("Authorization")
    calls = [
        ("get", "/x/alpha/tab", None),
        ("post", "/x/alpha/cmd/echo", {}),
        ("put", "/x/alpha/settings", {"key": "limit", "value": 1}),
        ("put", "/ext/alpha/enabled", {"enabled": False}),
    ]
    for method, path, body in calls:
        r = client.request(method, path, json=body)
        assert r.status_code == 401, path
    assert client.host.state.ext_enabled("alpha") is True


def test_tabbar_skips_extensions_without_a_tab(client):
    body = client.get("/").text
    assert 'data-tab="alpha"' in body and 'data-src="/x/alpha/tab"' in body
    assert 'data-tab="hidden"' not in body and "/x/hidden/tab" not in body
    assert 'data-tab="beta"' not in body  # disabled


def test_extension_css_linked_while_enabled(client):
    assert client.get("/static/x/alpha/ext.css").text == "p{}"
    assert "/static/x/alpha/ext.css" in client.get("/").text
    client.put("/ext/alpha/enabled", json={"enabled": False})
    assert "/static/x/alpha/ext.css" not in client.get("/").text


def test_tabbar_lists_enabled_extensions_in_order(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path)
    host.state.set_ext_enabled("iphone-guard", False)
    c = TestClient(create_app(host, autostart=False))
    body = c.get("/", headers=auth()).text
    order = [body.index(f">{n}<") for n in ("Clients", "Blocked", "Rules", "Activity")]
    assert order == sorted(order)
    assert body.index("Activity") < body.index("Settings")
    assert "iPhone Guard" not in body
    assert 'data-tab="web-ports"' in body  # extended-scan setting lives there

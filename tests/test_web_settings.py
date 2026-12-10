"""Global Settings tab: extension switches, engine, controller."""

import pytest
from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.web_host import auth, build_host


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path)
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def _row(html, name):
    start = html.index(f">{name}<")
    return html[html.rfind("<tr", 0, start) : html.index("</tr>", start)]


def test_settings_lists_extensions_with_core_lock(client):
    html = client.get("/partials/settings").text
    for name in ("Clients", "Blocked", "Rules", "iPhone Guard", "Web Ports"):
        assert f">{name}<" in html
    clients_row = _row(html, "Clients")
    assert ">core<" in clients_row and "disabled" in clients_row
    guard = _row(html, "iPhone Guard")
    assert "core" not in guard and "disabled" not in guard
    assert 'hx-put="/ext/iphone-guard/enabled"' in guard
    assert 'type="checkbox" checked' in guard
    assert "0 iPhones allowed" in guard
    assert "1 rules" in _row(html, "Rules")


def test_switch_reflects_disabled_extension(client):
    client.host.state.set_ext_enabled("iphone-guard", False)
    row = _row(client.get("/partials/settings").text, "iPhone Guard")
    assert 'type="checkbox" checked' not in row


def test_enabled_route_asks_htmx_to_refresh(client):
    r = client.put(
        "/ext/iphone-guard/enabled",
        data={"enabled": "false"},
        headers={"HX-Request": "true"},
    )
    assert r.status_code == 200 and r.headers["HX-Refresh"] == "true"
    assert r.json() == {"id": "iphone-guard", "enabled": False}


def test_engine_row_shows_mode(client):
    assert "DRY RUN" in client.get("/partials/settings").text
    client.host.engine.dry_run = False
    html = client.get("/partials/settings").text
    assert "LIVE" in html and "DRY RUN" not in html
    assert "Start" in html and "Stop" in html and "Restart" in html


def test_settings_shows_controller_failures(client):
    snap = client.host.snapshot
    snap._fetch = lambda: ([], False)
    snap.refresh()
    snap.refresh()
    client.host.runner.interval = 30
    html = client.get("/partials/settings").text
    assert "Controller" in html and "2" in html and "retry in 2 min" in html


def test_controller_healthy_has_no_retry(client):
    html = client.get("/partials/settings").text
    assert "retry in" not in html and "Controller" in html


def test_activity_uses_human_verbs(client):
    client.host.state.add_log({"ts": "t", "verb": "block", "mac": "aa", "ext": "rules"})
    assert "Blocked by Rules" in client.get("/partials/activity").text


def test_mutating_x_route_503_without_password(tmp_path, monkeypatch):
    monkeypatch.delenv("UI_PASSWORD", raising=False)
    c = TestClient(create_app(build_host(tmp_path), autostart=False))
    r = c.put("/x/blocked/settings", json={"key": "ttl_days", "value": 1})
    assert r.status_code == 503


def test_fields_macro_renders_each_type(client):
    html = client.get("/x/iphone-guard/tab").text
    assert "<textarea" in html and 'name="key" value="allowed_iphones"' in html
    assert 'type="number"' in client.get("/x/blocked/tab").text


def test_fields_macro_bool_text_and_escaping():
    from jinja2 import Environment, FileSystemLoader

    from app.extensions.base import Extension, Field
    from app.web.templating import TEMPLATES

    class Ext(Extension):
        id = "demo"
        name = "Demo"
        settings = [
            Field("on", "bool", "On"),
            Field("off", "bool", "Off"),
            Field("name", "text", "Name"),
            Field("macs", "mac_list", "Macs"),
        ]

    evil = '"><script>x</script>'
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)
    tpl = env.from_string(
        '{% from "macros/fields.html" import render_fields %}{{ render_fields(e, v) }}'
    )
    html = tpl.render(e=Ext(), v={"on": True, "off": False, "name": evil, "macs": [evil]})
    assert "<script>" not in html
    assert html.count("&lt;script&gt;") == 2  # input value + textarea body
    assert 'type="text" name="value" value="&#34;&gt;' in html
    assert 'name="value" value="true"' in html and 'name="value" value="false"' in html
    assert html.count('type="checkbox"') == 2
    assert html.count('type="checkbox" checked') == 1

"""The dashboard and the built-in extension tabs, rendered on a real Host."""

import re
from datetime import datetime
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.web_host import auth, build_host, real_extensions

ROWS = [
    {
        "mac": "aa:bb:cc:dd:ee:01",
        "hostname": "phone",
        "network": "LAN",
        "rx_bytes": 100,
        "signal": -50,
        "name": "iPhone-Alex",
    },
    {
        "mac": "cc:dd:ee:ff:00:12",
        "hostname": "nas",
        "ip": "192.168.0.12",
        "network": "LAN",
    },
]
SERVICES = [
    {"port": 443, "scheme": "https", "url": "https://192.168.0.12"},
    {"port": 8123, "scheme": "http", "url": "http://192.168.0.12:8123"},
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    prober = MagicMock()
    prober.lookup.side_effect = lambda ip, extended=False: SERVICES if ip == "192.168.0.12" else []
    host = build_host(tmp_path, rows=ROWS, extensions=real_extensions(prober))
    st = host.state
    st.set_ext_setting(
        "iphone-guard", "allowed_iphones", ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"]
    )
    st.add_log(
        {
            "ts": "t",
            "verb": "block",
            "mac": "aa:bb:cc:dd:ee:09",
            "message": "guard",
            "rule": "iphone-guard",
            "ext": "iphone-guard",
        }
    )
    st.add_log(
        {
            "ts": "t",
            "verb": "expire_unblock",
            "mac": "a2:99",
            "message": "expired",
            "rule": "expiry",
            "ext": "blocked",
        }
    )
    st.mark_blocked("a2:11:22:33:44:55", "manual", at=datetime(2026, 12, 1, 10, 0))
    st.mark_blocked("00:11:22:33:44:55", "manual", at=datetime(2026, 12, 2, 10, 0))
    st.device_names["00:11:22:33:44:55"] = "Kid PC"
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def test_dashboard_renders(client):
    r = client.get("/")
    assert r.status_code == 200
    body = r.text
    assert "Clients" in body and "Settings" in body


def test_dashboard_requires_auth(client):
    r = client.get("/", headers={"Authorization": ""})
    assert r.status_code == 401


def test_partials_require_auth(client):
    for path in (
        "/x/clients/tab",
        "/x/rules/tab",
        "/x/iphone-guard/tab",
        "/x/blocked/tab",
        "/partials/activity",
        "/partials/settings",
    ):
        r = client.get(path, headers={"Authorization": ""})
        assert r.status_code == 401, path


def test_clients_tab_shows_mac(client):
    r = client.get("/x/clients/tab")
    assert r.status_code == 200
    assert "aa:bb:cc:dd:ee:01" in r.text and "iPhone-Alex" in r.text


def test_clients_tab_shows_ip_and_web_links(client):
    body = client.get("/x/clients/tab").text
    assert ">IP<" in body
    assert 'href="https://192.168.0.12"' in body  # IP opens first service
    assert 'href="http://192.168.0.12:8123"' in body
    assert 'target="_blank"' in body and 'rel="noopener' in body


def test_clients_tab_without_web_ports_has_no_links(client):
    client.host.state.set_ext_enabled("web-ports", False)
    body = client.get("/x/clients/tab").text
    assert "192.168.0.12" in body and "ip-link" not in body


def test_clients_tab_actions_post_to_extension_commands(client):
    client.host.state.mark_blocked("cc:dd:ee:ff:00:12", "manual")
    body = client.get("/x/clients/tab").text
    assert 'hx-post="/x/blocked/cmd/block"' in body
    assert 'hx-post="/x/blocked/cmd/unblock"' in body
    assert 'hx-post="/x/clients/cmd/kick"' in body


def test_kick_command_from_the_clients_tab(client):
    r = client.post("/x/clients/cmd/kick", data={"mac": "AA:BB:CC:DD:EE:01"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    client.host.client.kick.assert_called_once_with("aa:bb:cc:dd:ee:01")


def test_activity_shows_entry(client):
    r = client.get("/partials/activity")
    assert "expire_unblock" in r.text and "guard" in r.text


def test_dashboard_has_tab_per_extension(client):
    body = client.get("/").text
    for name in ("Clients", "Blocked", "Rules", "iPhone Guard", "Activity"):
        assert f">{name}<" in body, name
    assert "Settings" in body


def test_rules_tab_shows_yaml_spec(client):
    r = client.get("/x/rules/tab")
    assert r.status_code == 200
    assert "example-kids-curfew" in r.text and "block" in r.text


def test_rules_tab_toggle_uses_form_encoding(client):
    r = client.post(
        "/x/rules/cmd/toggle", data={"name": "example-kids-curfew", "enabled": "false"}
    )
    assert r.json() == {"name": "example-kids-curfew", "enabled": False}
    assert client.host.state.rule_enabled("example-kids-curfew") is False


def test_iphone_guard_tab_shows_allowed_watched_and_log(client):
    body = client.get("/x/iphone-guard/tab").text
    assert 'hx-put="/x/iphone-guard/settings"' in body
    assert "aa:bb:cc:dd:ee:02" in body  # allowed list
    assert "Watched devices" in body and "iPhone-Alex" in body
    assert "online" in body and "offline" in body
    assert "guard" in body  # its own log


def test_iphone_guard_settings_form_saves_the_list(client):
    r = client.put(
        "/x/iphone-guard/settings",
        data={"key": "allowed_iphones", "value": "AA:BB:CC:DD:EE:03, "},
    )
    assert r.status_code == 200
    assert client.host.state.ext_setting("iphone-guard", "allowed_iphones") == [
        "aa:bb:cc:dd:ee:03"
    ]


def test_settings_partial_shows_engine(client):
    r = client.get("/partials/settings")
    assert r.status_code == 200
    assert "Start" in r.text and "Engine" in r.text
    assert "Allowed iPhones" not in r.text  # lives on the iPhone Guard tab


def test_activity_is_a_global_tab(client):
    body = client.get("/").text
    assert 'data-tab="activity"' in body
    assert 'id="panel-activity"' in body and 'data-src="/partials/activity"' in body


def test_tabs_are_hash_links_named_by_extension_id(client):
    """#tabName deep links; tabs keyed by id, not a shifting index."""
    body = client.get("/").text
    assert 'href="#clients"' in body
    assert 'href="#iphone-guard"' in body
    assert 'href="#settings"' in body
    assert 'href="#rule-1"' not in body and "iphone_guard" not in body


def test_panels_are_addressable_by_id(client):
    body = client.get("/").text
    assert 'id="panel-iphone-guard"' in body
    assert 'data-src="/x/iphone-guard/tab"' in body


def test_hash_routing_wired_up(client):
    body = client.get("/static/dashboard.js").text
    assert "hashchange" in body
    assert "location.hash" in body


def test_every_panel_declares_a_poll_interval(client):
    """All tabs auto-refresh, not just Clients."""
    body = client.get("/").text
    panels = re.findall(r'<section class="panel[^"]*"[^>]*>', body)
    assert len(panels) >= 6
    for p in panels:
        assert "data-poll=" in p, p


def test_polling_pauses_while_editing(client):
    """A refresh mid-edit would discard a half-typed param."""
    body = client.get("/static/dashboard.js").text
    assert "isEditing" in body
    assert "TEXTAREA" in body


def test_hyphenated_id_is_addressable(client):
    body = client.get("/static/dashboard.js").text
    assert "getElementById" in body
    assert "CSS.escape" in body


def test_blocked_tab_shows_list_expiry_and_ttl_control(client):
    body = client.get("/x/blocked/tab").text
    assert "a2:11:22:33:44:55" in body and "Kid PC" in body
    assert "2026-12-08" in body  # expiry date of the random MAC
    assert "never" in body  # hardware MAC
    assert 'hx-put="/x/blocked/settings"' in body
    assert 'value="7"' in body
    assert "expire_unblock" in body  # expiry log shown
    assert "2 blocked" in body


def test_blocked_tab_ttl_form_saves(client):
    r = client.put("/x/blocked/settings", data={"key": "ttl_days", "value": "3"})
    assert r.status_code == 200 and r.json() == {"key": "ttl_days", "value": 3}
    assert 'value="3"' in client.get("/x/blocked/tab").text


def test_blocked_tab_unblock_uses_form_encoding(client):
    r = client.post("/x/blocked/cmd/unblock", data={"mac": "00:11:22:33:44:55"})
    assert r.json() == {"ok": True}
    assert not client.host.state.is_blocked("00:11:22:33:44:55")


def test_mutation_inside_a_panel_reloads_it(client):
    """Unblock / Save refresh their tab at once instead of on the next poll."""
    body = client.get("/static/dashboard.js").text
    assert "htmx:afterRequest" in body

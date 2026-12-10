"""The Blocked tab (UniFi's list + annotations) and Clients' offline toggle."""

import re
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.remote_blocked import RemoteBlockedCache
from app.web.app import create_app
from tests.web_host import auth, build_host

T0 = datetime(2026, 12, 9, 12, 5)
ONLINE = {"mac": "aa:00:00:00:00:01", "hostname": "alpha", "ip": "192.168.0.9"}
EXT = "a2:00:00:00:00:09"  # blocked in UniFi by someone else, offline
GUARDED = "a2:00:00:00:00:07"  # blocked by iPhone Guard
OLD = "00:00:00:00:00:08"  # migrated block, author unknown
REMOTE = [
    {
        "_id": "u9",
        "mac": EXT.upper(),
        "blocked": True,
        "hostname": "ext-dev",
        "last_ip": "192.168.0.77",
        "last_connection_network_name": "Guest",
    },
    # Allow needs iPhone Guard's fingerprint; the measured rows rarely carry it.
    {
        "_id": "u7",
        "mac": GUARDED,
        "blocked": True,
        "oui": "Apple",
        "dev_vendor": 320,
        "dev_cat": 44,
    },
    {"_id": "u8", "mac": OLD, "blocked": True, "name": "Old TV"},
    {"_id": "u1", "mac": ONLINE["mac"], "blocked": True, "hostname": "alpha"},
]


def loaded_cache(rows=REMOTE):
    c = RemoteBlockedCache(
        lambda: ([dict(r) for r in rows], True), 120, wall=lambda: T0, first_delay=0
    )
    c.refresh_if_due()
    c.join()
    return c


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, rows=[ONLINE])
    host.remote_blocked = loaded_cache()
    host.client.rename.return_value = True
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def tab(c, ext):
    r = c.get(f"/x/{ext}/tab")
    assert r.status_code == 200, r.text
    return r.text


def row_of(body, mac):
    m = re.search(rf'<tr[^>]*data-mac="{mac}"[^>]*>.*?</tr>', body, re.S)
    assert m, f"no row for {mac}"
    return m.group(0)


# --- Blocked tab -------------------------------------------------------------


def test_blocked_tab_marks_external_blocks(client):
    body = tab(client, "blocked")
    row = row_of(body, EXT)
    assert "UniFi / external" in row and "ext-dev" in row
    assert "never" in row and "randomized" in row


def test_blocked_tab_names_who_blocked(client):
    st = client.host.state
    st.mark_blocked(GUARDED, "iphone-guard", at=T0 - timedelta(hours=2))
    st.mark_blocked(OLD, "unknown", at=T0 - timedelta(days=2))
    st.mark_blocked(ONLINE["mac"], "manual", at=T0 - timedelta(hours=1))
    body = tab(client, "blocked")
    assert "iPhone Guard" in row_of(body, GUARDED)
    assert "Daemon (before upgrade)" in row_of(body, OLD)
    assert "Old TV" in row_of(body, OLD)
    assert "Manual" in row_of(body, ONLINE["mac"])
    assert "hardware" in row_of(body, OLD)


def test_blocked_tab_shows_as_of_and_released_section(client):
    st = client.host.state
    st.mark_blocked("00:00:00:00:00:05", "iphone-guard")
    st.mark_released("00:00:00:00:00:05")
    body = tab(client, "blocked")
    assert "as of 12:05" in body
    assert "Released manually" in body
    assert "/x/blocked/cmd/clear_released" in body
    assert '{"mac": "00:00:00:00:00:05"}' in body
    assert "4 blocked" in body


def test_blocked_tab_lists_a_fresh_block_the_cache_has_not_seen(client):
    client.host.state.mark_blocked("00:00:00:00:00:06", "manual")
    assert "Manual" in row_of(tab(client, "blocked"), "00:00:00:00:00:06")


def test_blocked_tab_sorted_by_saved_view(client):
    r = client.put("/ui/view/blocked", json={"sort": "name", "dir": "asc"})
    assert r.status_code == 200, r.text
    body = tab(client, "blocked")
    names = [body.index(n) for n in ("alpha", "Apple", "ext-dev", "Old TV")]
    assert names == sorted(names)
    assert 'aria-sort="ascending"' in body


def test_blocked_tab_before_first_fetch(client):
    client.host.remote_blocked = RemoteBlockedCache(lambda: ([], True), 120)
    client.host.state.mark_blocked(GUARDED, "iphone-guard")
    body = tab(client, "blocked")
    assert "as of" not in body and "not loaded yet" in body
    assert "iPhone Guard" in row_of(body, GUARDED)


def test_web_layer_never_calls_the_controller_for_the_list(client):
    tab(client, "blocked")
    client.put("/ui/view/clients", json={"show_offline": True})
    tab(client, "clients")
    client.host.client.get_blocked_checked.assert_not_called()


def test_api_blocked_shape_unchanged(client):
    client.host.state.mark_blocked(GUARDED, "iphone-guard")
    data = client.get("/api/blocked").json()
    assert set(data) == {"block_ttl_days", "blocked"}
    assert [set(r) for r in data["blocked"]] == [
        {"mac", "name", "randomized", "since", "expires"}
    ]


def test_manual_unblock_from_the_tab_requests_a_refresh(client):
    calls = []
    client.host.remote_blocked.request_refresh = lambda: calls.append(1)
    r = client.post("/x/blocked/cmd/unblock", json={"mac": EXT})
    assert r.status_code == 200 and calls == [1]


# --- Clients: show blocked offline devices ------------------------------------


def test_show_offline_toggle_hidden_until_cache_has_data(client):
    assert "Show blocked offline devices" in tab(client, "clients")
    client.host.remote_blocked = RemoteBlockedCache(lambda: ([], True), 120)
    assert "Show blocked offline devices" not in tab(client, "clients")


def test_show_offline_off_by_default(client):
    body = tab(client, "clients")
    assert EXT not in body and 'class="offline' not in body


def test_show_offline_adds_dimmed_remote_rows(client):
    r = client.put("/ui/view/clients", json={"show_offline": True})
    assert r.status_code == 200 and r.json()["show_offline"] is True
    body = tab(client, "clients")
    row = row_of(body, EXT)
    assert 'class="offline' in row and "ext-dev" in row
    assert "192.168.0.77" in row and "Guest" in row
    assert "as of 12:05" in body
    assert "/x/blocked/cmd/unblock" in row and "/x/clients/cmd/kick" not in row
    assert "/x/iphone-guard/cmd/allow" in row_of(body, GUARDED)
    assert "rename-form" in row
    # The device in the snapshot is shown once, as the online row.
    assert body.count(f'data-mac="{ONLINE["mac"]}"') == 1
    assert 'class="offline' not in row_of(body, ONLINE["mac"])


def test_offline_row_never_probes_web_ports(client):
    prober = client.host.registry.get("web-ports").prober = MockProber()
    client.host.registry.set_enabled("web-ports", True)
    client.put("/ui/view/clients", json={"show_offline": True})
    tab(client, "clients")
    assert "192.168.0.77" not in prober.asked


def test_rename_offline_row_uses_remote_id(client):
    r = client.post("/x/clients/cmd/rename", json={"mac": EXT, "name": "Spare"})
    assert r.json() == {"ok": True, "error": None}
    client.host.client.rename.assert_called_once_with("u9", "Spare")
    rows, _ = client.host.remote_blocked.get()
    assert next(x for x in rows if x["mac"] == EXT)["name"] == "Spare"


class MockProber:
    def __init__(self):
        self.asked = []

    def lookup(self, ip, extended=False):
        self.asked.append(ip)
        return []

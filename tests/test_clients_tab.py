"""The Clients tab: saved search, sort, groups and columns, rendered on a real Host."""

import re
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.snapshot import ClientSnapshot
from app.state import State
from app.web.app import create_app
from tests.web_host import auth, build_host

ALPHA = {
    "mac": "aa:00:00:00:00:01",
    "hostname": "alpha",
    "ip": "192.168.0.9",
    "network": "LAN",
    "rx_bytes": 2048,
}
BRAVO = {
    "mac": "aa:00:00:00:00:02",
    "name": "Bravo",
    "ip": "192.168.0.10",
    "network": "IoT",
}
# An iPhone on a private (randomized) address: iPhone Guard offers "Allow".
PHONE = {
    "mac": "a2:00:00:00:00:03",
    "hostname": "phone",
    "ip": "192.168.0.20",
    "network": "LAN",
    "dev_vendor": 320,
    "dev_cat": 44,
}
ROWS = [ALPHA, BRAVO, PHONE]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, rows=ROWS)
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def save(client, **patch):
    r = client.put("/ui/view/clients", json=patch)
    assert r.status_code == 200, r.text


def tab(client):
    r = client.get("/x/clients/tab")
    assert r.status_code == 200, r.text
    return r.text


def order(body, *needles):
    return [body.index(n) for n in needles]


def test_rows_rendered_in_saved_sort_order(client):
    body = tab(client)  # default: name asc
    a, b, p = order(body, "alpha", "Bravo", "phone")
    assert a < b < p
    save(client, sort="ip", dir="desc")
    body = tab(client)
    twenty, ten, nine = order(body, "192.168.0.20", "192.168.0.10", "192.168.0.9<")
    assert twenty < ten < nine
    assert 'aria-sort="descending"' in body


def test_sort_header_puts_the_view(client):
    body = tab(client)
    assert 'hx-put="/ui/view/clients"' in body
    # Name is sorted asc now, so clicking it asks for desc.
    assert '{"dir": "desc", "sort": "name"}' in body
    assert '{"dir": "asc", "sort": "ip"}' in body


def test_filter_applied_from_saved_view(client):
    save(client, filter="BRAV")
    body = tab(client)
    assert "Bravo" in body and "alpha" not in body and "phone" not in body
    assert 'value="BRAV"' in body  # the search box shows the saved text


def test_filter_without_matches_shows_empty_state(client):
    save(client, filter="nothing-like-this")
    assert "No clients match" in tab(client)


def test_group_by_network_renders_group_headers_with_counts(client):
    save(client, group_by="network")
    body = tab(client)
    iot = re.search(r'data-group="IoT".*?<span class="count">(\d+)</span>', body, re.S)
    lan = re.search(r'data-group="LAN".*?<span class="count">(\d+)</span>', body, re.S)
    assert iot and iot.group(1) == "1"
    assert lan and lan.group(1) == "2"
    assert body.index('data-group="IoT"') < body.index('data-group="LAN"')


def test_collapsed_group_hides_rows(client):
    save(client, group_by="network", collapsed=["LAN"])
    body = tab(client)
    assert 'data-group="LAN"' in body and "Bravo" in body
    assert "alpha" not in body and "phone" not in body
    # The header offers to expand it again: the toggled list is sent back.
    assert '{"collapsed": []}' in body


def test_no_group_headers_when_not_grouping(client):
    save(client, collapsed=["All"])  # collapsing means nothing without groups
    body = tab(client)
    assert "data-group=" not in body and "alpha" in body


def test_web_column_absent_when_web_ports_disabled_even_if_saved(client):
    save(client, columns=["name", "ip", "web"])
    body = tab(client)
    assert ">Web<" in body and ">MAC<" not in body
    client.host.state.set_ext_enabled("web-ports", False)
    body = tab(client)
    assert ">Web<" not in body and ">IP<" in body
    client.host.state.set_ext_enabled("web-ports", True)
    assert ">Web<" in tab(client)


def test_all_columns_in_default_order(client):
    """Name, IP, MAC, then extension columns (registry order), then the rest."""
    head = tab(client).split("<thead>", 1)[1].split("</thead>", 1)[0]
    heads = ["Name", "IP", "MAC", "Blocked", "Expires", "Web", "Network", "Traffic"]
    pos = [head.index(f">{h}<") for h in heads + ["Signal"]]
    assert pos == sorted(pos)


def test_column_picker_lists_available_columns(client):
    save(client, columns=["name"])
    body = tab(client)
    assert 'class="col-picker"' in body
    assert re.search(r'value="name"\s+checked', body)
    assert re.search(r'value="mac"\s*>', body)  # offered, not shown


def test_unknown_saved_sort_falls_back_to_name(client):
    for bogus in ("bogus", "web"):  # unknown, and not sortable
        save(client, sort=bogus, dir="asc")
        body = tab(client)
        a, b, p = order(body, "alpha", "Bravo", "phone")
        assert a < b < p, bogus


def test_readable_cells(client):
    body = tab(client)
    assert "2.0 KB" in body  # traffic, not raw bytes
    assert 'data-copy="192.168.0.9"' in body and 'data-copy="aa:00:00:00:00:01"' in body
    assert 'onclick="copyText(this)"' in body
    # alpha has no UniFi name: dimmed with a rename pencil; Bravo is named.
    assert re.search(r'class="name unnamed"[^>]*>\s*alpha', body)
    assert re.search(r'class="name"[^>]*>\s*Bravo', body)


def test_badges_rendered_as_chips(client):
    client.host.state.set_ext_setting(
        "iphone-guard", "allowed_iphones", ["a2:00:00:00:00:03"]
    )
    body = tab(client)
    assert '<span class="chip">allowed iPhone</span>' in body
    assert re.search(r'<td class="col-tags">\s*<span class="chip">allowed iPhone', body)


def _set_snapshot(client, snapshot):
    client.host.snapshot = snapshot


def test_banner_when_controller_never_answered(client):
    snap = ClientSnapshot(lambda: ([], False))
    snap.refresh()
    _set_snapshot(client, snap)
    body = tab(client)
    assert "Waiting for first data from the controller" in body


def test_banner_when_stale(client):
    answers = iter([(ROWS, True), ([], False)])
    clock = iter([100.0, 220.0])
    now = [100.0]

    def tick():
        now[0] = next(clock, now[0])
        return now[0]

    snap = ClientSnapshot(lambda: next(answers), clock=tick, wall=datetime.now)
    snap.refresh()  # ok at t=100
    snap.refresh()  # fails; status read at t=220 -> 2 min old
    _set_snapshot(client, snap)
    body = tab(client)
    assert "Data from 2 min ago, controller not responding" in body
    assert "alpha" in body  # the last good rows still show


def test_no_banner_when_fresh(client):
    body = tab(client)
    assert "controller not responding" not in body and "Waiting for first" not in body


def test_row_actions_from_extensions_rendered(client):
    body = tab(client)
    rows = {
        mac: body[body.index(f'data-mac="{mac}"') :].split("</tr>", 1)[0]
        for mac in (ALPHA["mac"], BRAVO["mac"], PHONE["mac"])
    }
    assert 'hx-post="/x/iphone-guard/cmd/allow"' in rows[PHONE["mac"]]
    assert ">Allow<" in rows[PHONE["mac"]]
    for mac in (ALPHA["mac"], BRAVO["mac"]):
        assert "Allow" not in rows[mac]
        assert 'hx-post="/x/blocked/cmd/block"' in rows[mac] and ">Block<" in rows[mac]
        assert 'hx-post="/x/clients/cmd/kick"' in rows[mac]
        assert f'{{"mac": "{mac}"}}' in rows[mac]
    client.host.state.set_ext_enabled("iphone-guard", False)
    assert "/x/iphone-guard/cmd/allow" not in tab(client)


def test_kick_command(client):
    r = client.post("/x/clients/cmd/kick", json={"mac": "AA:00:00:00:00:01"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    client.host.client.kick.assert_called_once_with("aa:00:00:00:00:01")
    entry = State(client.host.state.path).log[-1]
    assert (entry["verb"], entry["mac"], entry["ext"]) == (
        "manual_kick",
        "aa:00:00:00:00:01",
        "clients",
    )


def test_kick_requires_auth(client):
    r = client.post(
        "/x/clients/cmd/kick",
        json={"mac": "aa:00:00:00:00:01"},
        headers={"Authorization": ""},
    )
    assert r.status_code == 401
    client.host.client.kick.assert_not_called()


def test_tab_never_reads_the_controller(client):
    tab(client)
    client.host.client.get_clients_checked.assert_not_called()
    client.host.client.get_clients.assert_not_called()


def test_group_by_status_and_select_reflects_saved_mode(client):
    client.host.state.mark_blocked(BRAVO["mac"], "manual")
    save(client, group_by="status")
    body = tab(client)
    assert body.index('data-group="Online"') < body.index('data-group="Blocked"')
    assert '<option value="status" selected>' in body


def test_saved_filter_is_escaped(client):
    save(client, filter='<b>"x')
    body = tab(client)
    assert "<b>" not in body and "&lt;b&gt;&#34;x" in body


def test_dashboard_js_handles_lists_and_copy(client):
    js = client.get("/static/dashboard.js").text
    assert "navigator.clipboard.writeText" in js
    assert "[data-patch]" in js and ".col-picker" in js


def _render_col_ip(c):
    from pathlib import Path

    from jinja2 import ChoiceLoader, Environment, FileSystemLoader, PrefixLoader

    import app.extensions.clients as pkg
    from app.web.templating import TEMPLATES

    own = FileSystemLoader(str(Path(pkg.__file__).parent / "templates"))
    loader = ChoiceLoader(
        [FileSystemLoader(str(TEMPLATES)), PrefixLoader({"clients": own})]
    )
    env = Environment(loader=loader, autoescape=True)
    return env.get_template("clients/col_ip.html").render(c=c, host=None)


def test_col_ip_links_first_service_or_plain():
    svc = [{"port": 80, "scheme": "http", "url": "http://10.0.0.5"}]
    linked = _render_col_ip({"ip": "10.0.0.5", "services": svc})
    assert 'class="ip-link"' in linked and 'href="http://10.0.0.5"' in linked
    plain = _render_col_ip({"ip": "10.0.0.5"})
    assert "ip-link" not in plain and ">10.0.0.5<" in plain
    assert 'data-copy="10.0.0.5"' in plain


def test_extensions_see_lowercase_mac(tmp_path):
    from app.extensions.base import Extension
    from app.extensions.clients import ClientsExtension

    seen = []

    class Recorder(Extension):
        id, name = "recorder", "Recorder"

        def badges(self, host, client):
            seen.append(("badges", client["mac"]))
            return []

        def row_actions(self, host, client):
            seen.append(("row_actions", client["mac"]))
            return []

        def annotate(self, host, client):
            seen.append(("annotate", client["mac"]))
            return {}

    host = build_host(
        tmp_path,
        rows=[{"mac": "AA:BB:CC:DD:EE:0F", "ip": "10.0.0.5"}],
        extensions=[ClientsExtension(), Recorder()],
    )
    row = ClientsExtension().tab_context(host, {})["groups"][0]["rows"][0]
    assert row["c"]["mac"] == row["mac"] == "aa:bb:cc:dd:ee:0f"
    assert sorted(seen) == [
        ("annotate", "aa:bb:cc:dd:ee:0f"),
        ("badges", "aa:bb:cc:dd:ee:0f"),
        ("row_actions", "aa:bb:cc:dd:ee:0f"),
    ]


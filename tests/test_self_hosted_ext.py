from pathlib import Path
from unittest.mock import MagicMock

import pytest

import app.extensions as exts_pkg
from app.extensions.clients import ClientsExtension
from app.extensions.self_hosted import SelfHostedExtension, make
from app.extensions.self_hosted.identify import UNKNOWN, Signals
from app.extensions.self_hosted.signatures import Signature
from app.extensions.web_ports import WebPortsExtension
from tests.web_host import build_host

SIGS = [Signature("Grafana", ports=((3000, "http"),), title="grafana")]
MAC = "aa:bb:cc:dd:ee:01"
ROWS = [
    {"mac": MAC, "ip": "10.0.0.5", "hostname": "docker-grafana"},
    {"mac": "aa:bb:cc:dd:ee:02", "ip": "10.0.0.6", "hostname": "docker-x"},
    {"mac": "aa:bb:cc:dd:ee:03", "ip": "10.0.0.7", "hostname": "printer"},
    {"mac": "aa:bb:cc:dd:ee:04", "hostname": "offline-thing"},
]
SERVICES = {
    "10.0.0.5": [{"port": 3000, "scheme": "http", "url": "http://10.0.0.5:3000"}],
    "10.0.0.6": [{"port": 7777, "scheme": "http", "url": "http://10.0.0.6:7777"}],
}


def build(tmp_path, rows=ROWS, services=SERVICES, with_web_ports=True):
    prober = MagicMock()
    prober.lookup.side_effect = lambda ip, extended=False: services.get(ip, [])
    fp = MagicMock()
    fp.lookup.side_effect = lambda ip, port, scheme: (
        Signals(port, scheme, title="Grafana") if port == 3000 else None
    )
    ext = SelfHostedExtension(prober, fp, SIGS)
    all_ = [ClientsExtension(), ext] + ([WebPortsExtension(prober)] if with_web_ports else [])
    root = Path(exts_pkg.__file__).parent
    for e in all_:
        e.template_dir = root / e.id.replace("-", "_") / "templates"
    host = build_host(tmp_path, rows=rows, extensions=all_)
    host.state.set_ext_enabled("web-ports", with_web_ports)
    return host, ext


def test_identity():
    ext = make({})
    assert (ext.id, ext.name, ext.order, ext.core) == ("self-hosted", "Self-Hosted", 70, False)


def test_services_empty_without_ip_or_prober_or_web_ports(tmp_path):
    host, ext = build(tmp_path)
    assert ext.services(host, {"mac": MAC}) == []
    assert SelfHostedExtension(None).services(host, {"ip": "10.0.0.5"}) == []
    host2, ext2 = build(tmp_path, with_web_ports=False)
    assert ext2.services(host2, ROWS[0]) == []


def test_annotate_names_service_and_host_group(tmp_path):
    host, ext = build(tmp_path)
    host.state.extensions["clients"] = {}
    from app.core.ui_state import UiState
    UiState(host.state).set_group_rules([{"name": "Docker", "prefixes": ["docker-"], "vendors": []}])
    got = ext.annotate(host, ROWS[0])
    assert got["service"].name == "Grafana" and got["host_group"] == "Docker"
    assert ext.annotate(host, ROWS[3]) == {"service": None, "host_group": ""}


def test_label_command_saves_clears_and_wins(tmp_path):
    host, ext = build(tmp_path)
    ext.handle(host, "label", {"mac": MAC.upper(), "label": "  Metrics  "})
    assert ext.services(host, ROWS[0])[0].name == "Metrics"
    assert ext.labels(host) == {MAC: "Metrics"}
    ext.handle(host, "label", {"mac": MAC, "label": ""})
    assert ext.services(host, ROWS[0])[0].name == "Grafana"


def test_label_ip_fallback_and_validation(tmp_path):
    host, ext = build(tmp_path)
    ext.handle(host, "label", {"ip": "10.0.0.9", "label": "x" * 100})
    assert len(ext.labels(host)["10.0.0.9"]) == 64
    with pytest.raises(ValueError):
        ext.handle(host, "label", {"label": "x"})


def test_label_survives_ip_change(tmp_path):
    host, ext = build(tmp_path)
    ext.handle(host, "label", {"mac": MAC, "label": "Metrics"})
    moved = {**ROWS[0], "ip": "10.0.0.6"}
    assert ext.services(host, moved)[0].name == "Metrics"


def test_tab_groups_unknown_first_and_ungrouped_last(tmp_path):
    host, ext = build(tmp_path)
    from app.core.ui_state import UiState
    UiState(host.state).set_group_rules([{"name": "Docker", "prefixes": ["docker-"], "vendors": []}])
    ctx = ext.tab_context(host, {})
    assert [g["name"] for g in ctx["groups"]] == ["Docker"]
    assert [r["s"].name for r in ctx["groups"][0]["rows"]] == [UNKNOWN, "Grafana"]
    assert ctx["unknown"] == 1 and ctx["web_ports_on"]


def test_columns_contributed_to_clients(tmp_path):
    host, _ = build(tmp_path)
    keys = [c.key for c in ClientsExtension().available_columns(host)]
    assert "service" in keys and "host" in keys
    host.state.set_ext_enabled("self-hosted", False)
    keys = [c.key for c in ClientsExtension().available_columns(host)]
    assert "service" not in keys


def test_on_step_applies_ttl(tmp_path):
    host, ext = build(tmp_path)
    host.state.set_ext_setting("self-hosted", "fingerprint_ttl_minutes", 10)
    ext.on_step(host)
    ext.fingerprinter.set_ttl.assert_called_with(600.0)


def test_tab_renders_service_confidence_and_hidden_label_form(tmp_path):
    from tests.web_host import render_tab

    host, ext = build(tmp_path)
    html = render_tab(ext, host)
    assert "Grafana" in html and "chip conf-certain" in html
    assert 'href="http://10.0.0.5:3000"' in html
    assert 'hx-post="/x/self-hosted/cmd/label"' in html
    assert f'name="mac" value="{MAC}"' in html and 'maxlength="64"' in html


def test_hostile_title_is_escaped(tmp_path):
    from tests.web_host import render_tab

    host, ext = build(tmp_path)
    ext.fingerprinter.lookup.side_effect = lambda ip, port, scheme: Signals(
        port, scheme, title="<script>alert(1)</script>")
    html = render_tab(ext, host)
    assert "&lt;script&gt;" in html and "<script>alert" not in html


def test_empty_state_when_web_ports_off(tmp_path):
    from tests.web_host import render_tab

    host, ext = build(tmp_path, with_web_ports=False)
    assert "needs Web Ports" in render_tab(ext, host)


def test_clients_tab_shows_service_cell(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.web.app import create_app
    from tests.web_host import auth

    monkeypatch.setenv("UI_PASSWORD", "secret")
    host, _ = build(tmp_path)
    body = TestClient(create_app(host, autostart=False)).get("/x/clients/tab", headers=auth()).text
    assert "<th" in body and "Service" in body and "Grafana" in body


# --- suspected servers only ------------------------------------------------

def _host(tmp_path, rows, services):
    return build(tmp_path, rows=rows, services=services)


def test_port_80_only_device_is_skipped_even_when_wired_and_named(tmp_path):
    rows = [{"mac": "aa:bb:cc:00:00:01", "ip": "10.0.0.20", "name": "Attic-Thing", "is_wired": True}]
    svc = {"10.0.0.20": [{"port": 80, "scheme": "http", "url": "http://10.0.0.20"}]}
    host, ext = _host(tmp_path, rows, svc)
    assert ext.services(host, rows[0]) == []
    ext.prober.lookup.assert_any_call("10.0.0.20", True)  # wired+named is scanned


def test_virtual_mac_is_listed_on_port_80_only(tmp_path):
    rows = [{"mac": "02:42:c0:a8:00:99", "ip": "10.0.0.21"}]
    svc = {"10.0.0.21": [{"port": 80, "scheme": "http", "url": "http://10.0.0.21"}]}
    host, ext = _host(tmp_path, rows, svc)
    assert len(ext.services(host, rows[0])) == 1


def test_wireless_unnamed_device_with_generic_ports_is_never_scanned_wide(tmp_path):
    rows = [{"mac": "aa:bb:cc:00:00:02", "ip": "10.0.0.22", "is_wired": False}]
    svc = {"10.0.0.22": [{"port": 80, "scheme": "http", "url": "http://10.0.0.22"}]}
    host, ext = _host(tmp_path, rows, svc)
    assert ext.services(host, rows[0]) == []
    assert ("10.0.0.22", True) not in [c.args for c in ext.prober.lookup.call_args_list]


def test_deny_list_excludes_non_generic_port_but_pin_overrides(tmp_path):
    rows = [{"mac": "aa:bb:cc:00:00:03", "ip": "10.0.0.23", "oui": "Reolink Innovation", "is_wired": True}]
    svc = {"10.0.0.23": [{"port": 9000, "scheme": "http", "url": "http://10.0.0.23:9000"}]}
    host, ext = _host(tmp_path, rows, svc)
    assert ext.services(host, rows[0]) == []
    ext.handle(host, "server", {"mac": "aa:bb:cc:00:00:03"})
    assert len(ext.services(host, rows[0])) == 1
    ext.handle(host, "server", {"mac": "aa:bb:cc:00:00:03"})  # toggles back off
    assert ext.services(host, rows[0]) == []


def test_server_row_action_label_follows_pin(tmp_path):
    host, ext = build(tmp_path)
    c = {"mac": MAC, "ip": "10.0.0.5"}
    assert [a.label for a in ext.row_actions(host, c)] == ["Mark as server"]
    ext.handle(host, "server", {"mac": MAC})
    assert [a.label for a in ext.row_actions(host, c)] == ["Unmark server"]


def test_group_by_device_name_groups_each_device_together(tmp_path):
    host, ext = build(tmp_path)
    host.state.set_ext_setting(ext.id, "group_by", "device")
    ctx = ext.tab_context(host, {})
    names = [g["name"] for g in ctx["groups"]]
    assert names == sorted(set(names), key=str.casefold)
    assert all(len({r["c"]["mac"] for r in g["rows"]}) == 1 for g in ctx["groups"])


def test_group_by_setting_accepts_only_known_choices():
    from app.extensions.self_hosted.extension import SelfHostedExtension
    f = SelfHostedExtension().field("group_by")
    assert f.coerce("device") == "device"
    with pytest.raises(ValueError):
        f.coerce("nonsense")


def test_label_applies_to_one_service_not_the_whole_device(tmp_path):
    rows = [{"mac": MAC, "ip": "10.0.0.5", "hostname": "docker-grafana"}]
    two = {"10.0.0.5": [{"port": 3000, "scheme": "http", "url": "http://10.0.0.5:3000"},
                        {"port": 3001, "scheme": "http", "url": "http://10.0.0.5:3001"}]}
    host, ext = build(tmp_path, rows=rows, services=two)
    ext.handle(host, "label", {"mac": MAC, "port": "3001", "label": "Uptime Kuma"})
    names = {s.port: s.name for s in ext.services(host, rows[0])}
    assert names[3001] == "Uptime Kuma" and names[3000] == "Grafana"
    ext.handle(host, "label", {"mac": MAC, "port": "3001", "label": ""})
    assert "Uptime Kuma" not in {s.name for s in ext.services(host, rows[0])}


def test_old_device_wide_label_only_applies_to_a_single_service_device(tmp_path):
    rows = [{"mac": MAC, "ip": "10.0.0.5", "hostname": "docker-grafana"}]
    two = {"10.0.0.5": [{"port": 3000, "scheme": "http", "url": "http://10.0.0.5:3000"},
                        {"port": 3001, "scheme": "http", "url": "http://10.0.0.5:3001"}]}
    host, ext = build(tmp_path, rows=rows, services=two)
    host.state.set_ext_setting(ext.id, "labels", {MAC: "Old"})
    assert "Old" not in {s.name for s in ext.services(host, rows[0])}

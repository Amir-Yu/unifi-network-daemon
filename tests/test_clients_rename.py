"""Rename a device from the Clients tab: written to UniFi, never stored here."""

import pytest
from fastapi.testclient import TestClient

from app.extensions.clients.groups import add_rule
from app.state import State
from app.web.app import create_app
from tests.web_host import auth, build_host

MSG = "UniFi did not confirm the rename (timeout or error). Try again."
HTMX = {"HX-Request": "true"}
OPT_IN = {**HTMX, "X-Inline-Error": "1"}  # what an opted-in form sends
ROWS = [
    {"mac": "AA:BB:00:00:00:01", "_id": "u1", "name": "Old", "hostname": "h1"},
    {"mac": "aa:bb:00:00:00:02", "user_id": "u2", "hostname": "h2"},
    {"mac": "aa:bb:00:00:00:03", "hostname": "no-id"},
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, rows=ROWS)
    host.client.rename.return_value = True
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def rename(c, mac, name, **kw):
    return c.post("/x/clients/cmd/rename", json={"mac": mac, "name": name}, **kw)


def name_of(host, mac):
    return next(r for r in host.snapshot.rows() if r["mac"].lower() == mac).get("name")


def test_rename_updates_snapshot_on_success(client):
    r = rename(client, "AA:BB:00:00:00:01", "  Kitchen ")
    assert r.json() == {"ok": True, "error": None}
    client.host.client.rename.assert_called_once_with("u1", "Kitchen")
    assert name_of(client.host, "aa:bb:00:00:00:01") == "Kitchen"


def test_rename_uses_user_id_key(client):
    rename(client, "aa:bb:00:00:00:02", "X")
    client.host.client.rename.assert_called_once_with("u2", "X")


def test_rename_empty_clears_name(client):
    assert rename(client, "aa:bb:00:00:00:01", "  ").json()["ok"] is True
    client.host.client.rename.assert_called_once_with("u1", "")
    assert name_of(client.host, "aa:bb:00:00:00:01") == ""


def test_rename_failure_returns_error_and_keeps_snapshot(client):
    client.host.client.rename.return_value = False
    r = rename(client, "aa:bb:00:00:00:01", "New")
    assert r.status_code == 200 and r.json() == {"ok": False, "error": MSG}
    assert name_of(client.host, "aa:bb:00:00:00:01") == "Old"
    log = State(client.host.state.path).log
    assert not [e for e in log if e["verb"] == "manual_rename"]


def test_rename_logs_manual_action(client):
    rename(client, "AA:BB:00:00:00:01", "Kitchen")
    e = State(client.host.state.path).log[-1]
    assert (e["verb"], e["mac"], e["ext"], e["rule"]) == (
        "manual_rename",
        "aa:bb:00:00:00:01",
        "clients",
        "manual",
    )
    assert "Kitchen" in e["message"]


def test_rename_unknown_mac_is_400(client):
    r = rename(client, "ff:ff:ff:ff:ff:ff", "x")
    assert r.status_code == 400 and "device not found" in r.text
    client.host.client.rename.assert_not_called()


def test_rename_without_user_id_is_400(client):
    assert rename(client, "aa:bb:00:00:00:03", "x").status_code == 400
    client.host.client.rename.assert_not_called()


def test_rename_bad_payload_is_400(client):
    r = client.post("/x/clients/cmd/rename", json={"mac": "a", "name": 5})
    assert r.status_code == 400


def test_rename_requires_auth(client):
    r = client.post("/x/clients/cmd/rename", json={}, headers={"Authorization": ""})
    assert r.status_code == 401


def test_rename_does_not_hold_lock(client):
    held = []
    client.host.client.rename.side_effect = lambda *a: (
        held.append(client.host.lock.locked()) or True
    )
    rename(client, "aa:bb:00:00:00:01", "x")
    assert held == [False]


def test_htmx_failure_returns_fragment_and_marker(client):
    client.host.client.rename.return_value = False
    r = rename(client, "aa:bb:00:00:00:01", "x", headers=OPT_IN)
    assert r.status_code == 200 and r.text == MSG
    assert r.headers["HX-Reswap"] == "innerHTML"
    assert r.headers["X-Cmd-Failed"] == "1"


def test_htmx_success_stays_json(client):
    ok = rename(client, "aa:bb:00:00:00:01", "x", headers=OPT_IN)
    assert ok.json() == {"ok": True, "error": None}
    assert "HX-Reswap" not in ok.headers


def test_hostile_name_rendered_escaped(client):
    client.host.snapshot.patch("aa:bb:00:00:00:01", name='<script>x</script>"é')
    html = client.get("/x/clients/tab").text
    assert "&lt;script&gt;" in html and "<script>x" not in html


def test_pencil_on_every_row_with_user_id_only(client):
    html = client.get("/x/clients/tab").text
    assert html.count('class="rename"') == 2  # u1 (named) and u2, not the id-less row


def test_group_add_rejects_reserved_other():
    for n in ("Other", " other ", "OTHER"):
        with pytest.raises(ValueError):
            add_rule([], {"name": n, "prefixes": ["a"]})


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "X", "prefixes": [f"p{i}" for i in range(21)]},
        {"name": "X", "vendors": [f"v{i}" for i in range(21)]},
        {"name": "X", "prefixes": ["a" * 65]},
        {"name": "X", "vendors": ["b" * 65]},
        {"name": "n" * 65, "prefixes": ["a"]},
    ],
)
def test_group_add_caps_inputs(payload):
    with pytest.raises(ValueError):
        add_rule([], payload)


def test_group_add_caps_rule_count_and_accepts_limits():
    rules = [{"name": f"g{i}", "prefixes": ["a"], "vendors": []} for i in range(50)]
    with pytest.raises(ValueError):
        add_rule(rules, {"name": "new", "prefixes": ["a"]})
    full = {"name": "n" * 64, "prefixes": ["a" * 64] * 20, "vendors": ["v"] * 20}
    assert len(add_rule([], full)) == 1


def test_htmx_400_returns_escaped_fragment_with_status(client):
    r = rename(client, "ff:ff:ff:ff:ff:ff", "x", headers=OPT_IN)
    assert r.status_code == 400 and r.text == "device not found"
    assert r.headers["HX-Reswap"] == "innerHTML"
    assert r.headers["X-Cmd-Failed"] == "1"
    assert r.headers["content-type"].startswith("text/html")


def test_htmx_400_escapes_message(client):
    body = {"name": "<b>x</b>", "prefixes": ["a"]}
    assert client.post("/x/clients/cmd/group_add", json=body).status_code == 200
    r = client.post("/x/clients/cmd/group_add", json=body, headers=OPT_IN)
    assert r.status_code == 400 and "&lt;b&gt;" in r.text and "<b>" not in r.text


def test_htmx_without_marker_gets_json_400(client):
    r = rename(client, "ff:ff:ff:ff:ff:ff", "x", headers=HTMX)
    assert r.status_code == 400 and r.json() == {"detail": "device not found"}
    assert "HX-Reswap" not in r.headers and "X-Cmd-Failed" not in r.headers


def test_htmx_without_marker_gets_json_ok_false(client):
    client.host.client.rename.return_value = False
    r = rename(client, "aa:bb:00:00:00:01", "x", headers=HTMX)
    assert r.status_code == 200 and r.json() == {"ok": False, "error": MSG}
    assert "HX-Reswap" not in r.headers and "X-Cmd-Failed" not in r.headers


def test_forms_opt_in_with_marker_and_error_slot(client):
    html = client.get("/x/clients/tab").text
    assert html.count("X-Inline-Error") == 3  # two rename forms + group_add
    assert 'class="group-error"' in html
    assert 'hx-target="find .group-error"' in html


def test_plain_400_stays_json(client):
    r = rename(client, "ff:ff:ff:ff:ff:ff", "x")
    assert r.status_code == 400 and r.json() == {"detail": "device not found"}
    assert "X-Cmd-Failed" not in r.headers

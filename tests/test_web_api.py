"""The frozen /api/* compatibility routes (README "Web API"), on a real Host."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.state import State
from app.web.app import create_app
from tests.web_host import auth as _auth
from tests.web_host import build_host

ROWS = [{"mac": "aa:bb:cc:dd:ee:01", "hostname": "x"}]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, rows=ROWS)
    host.state.set_ext_setting("iphone-guard", "allowed_iphones", ["aa:bb:cc:dd:ee:01"])
    host.state.add_log({"verb": "block", "mac": "aa:bb:cc:dd:ee:01", "ext": "rules"})
    c = TestClient(create_app(host, autostart=False))
    c.host = host
    return c


def _saved(client):
    return State(client.host.state.path)


def test_get_clients_authed(client):
    r = client.get("/api/clients", headers=_auth())
    assert r.status_code == 200
    assert r.json()[0]["mac"] == "aa:bb:cc:dd:ee:01"
    assert r.json()[0]["blocked"] is False
    assert r.json()[0]["services"] == []


def test_get_clients_carries_web_services_only_while_web_ports_on(
    tmp_path, monkeypatch
):
    from unittest.mock import MagicMock

    from tests.web_host import real_extensions

    monkeypatch.setenv("UI_PASSWORD", "secret")
    prober = MagicMock()
    prober.lookup.side_effect = lambda ip, extended=False: (
        [{"port": 80, "scheme": "http", "url": "http://10.0.0.5"}] if ip else []
    )
    rows = [{"mac": "aa:bb:cc:dd:ee:01", "ip": "10.0.0.5"}, {"mac": "cc:dd:ee:ff:00:02"}]
    host = build_host(tmp_path, rows=rows, extensions=real_extensions(prober))
    c = TestClient(create_app(host, autostart=False))
    out = {r["mac"]: r for r in c.get("/api/clients", headers=_auth()).json()}
    assert out["aa:bb:cc:dd:ee:01"]["services"][0]["url"] == "http://10.0.0.5"
    assert out["cc:dd:ee:ff:00:02"]["services"] == []
    host.state.set_ext_enabled("web-ports", False)
    prober.lookup.reset_mock()
    assert all(r["services"] == [] for r in c.get("/api/clients", headers=_auth()).json())
    prober.lookup.assert_not_called()


def test_get_clients_never_calls_the_controller(client):
    client.get("/api/clients", headers=_auth())
    client.host.client.get_clients_checked.assert_not_called()
    client.host.client.get_clients.assert_not_called()


def test_get_rules_authed(client):
    rules = client.get("/api/rules", headers=_auth()).json()
    assert rules[0]["name"] == "iphone-guard"
    assert rules == [
        {"name": "iphone-guard", "kind": "code", "enabled": True},
        {"name": "example-kids-curfew", "kind": "yaml", "enabled": True},
    ]


def test_patch_rule_requires_auth(client):
    r = client.patch("/api/rules/iphone_guard", json={"enabled": False})
    assert r.status_code == 401


def test_patch_rule_with_auth(client):
    r = client.patch(
        "/api/rules/iphone_guard", json={"enabled": False}, headers=_auth()
    )
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert _saved(client).ext_enabled("iphone-guard") is False
    client.patch("/api/rules/iphone-guard", json={"enabled": True}, headers=_auth())
    assert _saved(client).ext_enabled("iphone-guard") is True


def test_patch_rule_toggles_a_yaml_rule(client):
    r = client.patch(
        "/api/rules/example-kids-curfew", json={"enabled": False}, headers=_auth()
    )
    assert r.status_code == 200
    assert _saved(client).rule_enabled("example-kids-curfew") is False
    assert client.get("/api/rules", headers=_auth()).json()[1]["enabled"] is False


def test_patch_unknown_rule_404(client):
    r = client.patch("/api/rules/nope", json={"enabled": False}, headers=_auth())
    assert r.status_code == 404


def test_patch_rule_wrong_password(client):
    r = client.patch(
        "/api/rules/iphone_guard", json={"enabled": False}, headers=_auth("nope")
    )
    assert r.status_code == 401


def test_post_action_with_auth(client):
    r = client.post(
        "/api/action", json={"verb": "block", "mac": "aa:bb:cc:dd:ee:01"}, headers=_auth()
    )
    assert r.status_code == 200 and r.json()["ok"] is True
    client.host.client.block.assert_called_once_with("aa:bb:cc:dd:ee:01")
    assert _saved(client).is_blocked("aa:bb:cc:dd:ee:01")


def test_post_action_unblock_and_kick(client):
    client.host.state.mark_blocked("aa:bb:cc:dd:ee:01", "manual")
    r = client.post(
        "/api/action", json={"verb": "unblock", "mac": "AA:BB:CC:DD:EE:01"}, headers=_auth()
    )
    assert r.json() == {"ok": True}
    client.host.client.unblock.assert_called_once_with("aa:bb:cc:dd:ee:01")
    r = client.post(
        "/api/action", json={"verb": "kick", "mac": "aa:bb:cc:dd:ee:01"}, headers=_auth()
    )
    assert r.json() == {"ok": True}
    client.host.client.kick.assert_called_once_with("aa:bb:cc:dd:ee:01")
    entry = _saved(client).log[-1]
    assert (entry["verb"], entry["ext"], entry["rule"]) == (
        "manual_kick",
        "clients",
        "manual",
    )


def test_post_action_unknown_verb_is_not_ok(client):
    r = client.post(
        "/api/action", json={"verb": "nope", "mac": "aa:bb:cc:dd:ee:01"}, headers=_auth()
    )
    assert r.status_code == 200 and r.json() == {"ok": False}


@pytest.mark.parametrize("mac", [None, "", "  ", 5])
def test_post_action_bad_mac_is_400(client, mac):
    for verb in ("block", "unblock", "kick"):
        r = client.post("/api/action", json={"verb": verb, "mac": mac}, headers=_auth())
        assert r.status_code == 400, (verb, mac)
    client.host.client.block.assert_not_called()
    client.host.client.kick.assert_not_called()


def test_put_allowed_with_auth(client):
    r = client.put("/api/allowed", json={"macs": ["AA:BB:CC:DD:EE:01", "cc:dd:ee:ff:00:02"]}, headers=_auth())
    assert r.status_code == 200
    assert r.json() == {"allowed": ["aa:bb:cc:dd:ee:01", "cc:dd:ee:ff:00:02"]}
    assert _saved(client).ext_setting("iphone-guard", "allowed_iphones") == [
        "aa:bb:cc:dd:ee:01",
        "cc:dd:ee:ff:00:02",
    ]


def test_get_allowed_authed(client):
    assert client.get("/api/allowed", headers=_auth()).json() == {"allowed": ["aa:bb:cc:dd:ee:01"]}


def test_put_rule_param_requires_auth(client):
    r = client.put(
        "/api/rules/iphone_guard/params",
        json={"key": "allowed_iphones", "value": ["aa:bb:cc:dd:ee:01"]},
    )
    assert r.status_code == 401


def test_put_rule_param_with_auth(client):
    r = client.put(
        "/api/rules/iphone_guard/params",
        json={"key": "allowed_iphones", "value": ["CC:DD:EE:FF:00:02"]},
        headers=_auth(),
    )
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert _saved(client).ext_setting("iphone-guard", "allowed_iphones") == ["cc:dd:ee:ff:00:02"]


def test_put_rule_param_bad_value_400(client):
    r = client.put(
        "/api/rules/iphone-guard/params",
        json={"key": "allowed_iphones", "value": 5},
        headers=_auth(),
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "allowed_iphones: expected a list of MACs"


def test_put_rule_param_unknown_key_400(client):
    for name in ("iphone-guard", "example-kids-curfew"):
        r = client.put(
            f"/api/rules/{name}/params",
            json={"key": "nope", "value": 1},
            headers=_auth(),
        )
        assert r.status_code == 400, name
    assert _saved(client).rule_params == {}


def test_put_rule_param_unknown_404(client):
    r = client.put(
        "/api/rules/nope/params", json={"key": "x", "value": 1}, headers=_auth()
    )
    assert r.status_code == 404


def test_get_log_authed(client):
    assert client.get("/api/log", headers=_auth()).json() == [
        {"verb": "block", "mac": "aa:bb:cc:dd:ee:01", "ext": "rules"}
    ]


def test_engine_status_authed(client):
    r = client.get("/api/engine/status", headers=_auth())
    assert r.status_code == 200
    assert r.json() == {"running": False, "interval": 60, "fetching": False}


def test_engine_start_requires_auth(client):
    assert client.post("/api/engine/start").status_code == 401


def test_engine_start_with_auth(client):
    r = client.post("/api/engine/start", headers=_auth())
    assert r.status_code == 200
    assert r.json()["started"] is True and r.json()["running"] is True
    assert client.post("/api/engine/start", headers=_auth()).json()["started"] is False


def test_engine_stop_with_auth(client):
    client.post("/api/engine/start", headers=_auth())
    r = client.post("/api/engine/stop", headers=_auth())
    assert r.status_code == 200
    assert r.json()["running"] is False


def test_engine_restart_with_auth(client):
    r = client.post("/api/engine/restart", headers=_auth())
    assert r.status_code == 200
    assert r.json()["running"] is True and r.json()["interval"] == 60


def test_mutation_503_without_password(tmp_path, monkeypatch):
    monkeypatch.delenv("UI_PASSWORD", raising=False)
    c = TestClient(create_app(build_host(tmp_path), autostart=False))
    r = c.patch("/api/rules/x", json={"enabled": False})
    assert r.status_code == 503


def test_get_blocked_authed(client):
    client.host.state.mark_blocked("a2:11", "manual", at=datetime(2026, 12, 1, 10, 0))
    r = client.get("/api/blocked", headers=_auth())
    assert r.json() == {
        "block_ttl_days": 7,
        "blocked": [
            {
                "mac": "a2:11",
                "name": "a2:11",
                "randomized": True,
                "since": "2026-12-01T10:00:00",
                "expires": "2026-12-08T10:00:00",
            }
        ],
    }


def test_get_blocked_omits_released_and_annotations(client):
    st = client.host.state
    st.mark_blocked("a2:11", "iphone-guard", at=datetime(2026, 12, 1, 10, 0))
    st.mark_blocked("a2:22", "rules", at=datetime(2026, 12, 1, 10, 0))
    st.mark_released("a2:22")
    rows = client.get("/api/blocked", headers=_auth()).json()["blocked"]
    assert [r["mac"] for r in rows] == ["a2:11"]
    assert set(rows[0]) == {"mac", "name", "randomized", "since", "expires"}


def test_put_block_ttl_requires_auth(client):
    assert client.put("/api/settings/block_ttl", json={"days": 3}).status_code == 401


def test_put_block_ttl_with_auth(client):
    r = client.put("/api/settings/block_ttl", json={"days": "3"}, headers=_auth())
    assert r.status_code == 200
    assert r.json() == {"ok": True, "block_ttl_days": 3}
    assert _saved(client).ext_setting("blocked", "ttl_days") == 3


def test_put_block_ttl_bad_value_is_400(client):
    for bad in (-1, "abc", None):
        r = client.put("/api/settings/block_ttl", json={"days": bad}, headers=_auth())
        assert r.status_code == 400, bad


# --- cross-site guard on bodiless mutating routes ----------------------------


def test_cross_site_bodiless_post_is_refused(client):
    client.post("/api/engine/start", headers=_auth())
    headers = {**_auth(), "Sec-Fetch-Site": "cross-site"}
    for path in ("start", "stop", "restart"):
        r = client.post(f"/api/engine/{path}", headers=headers)
        assert r.status_code == 403
    assert client.get("/api/engine/status", headers=_auth()).json()["running"] is True  # untouched


def test_bodiless_post_with_hx_request_is_allowed(client):
    headers = {**_auth(), "Sec-Fetch-Site": "same-site", "HX-Request": "true"}
    assert client.post("/api/engine/stop", headers=headers).status_code == 200


def test_bodiless_post_without_fetch_metadata_is_allowed(client):
    # curl and other non-browser clients send no Sec-Fetch-Site
    assert client.post("/api/engine/stop", headers=_auth()).status_code == 200


def test_cross_site_json_put_is_not_blocked_by_the_guard(client):
    # A JSON content type forces a CORS preflight, so the guard lets it by.
    headers = {**_auth(), "Sec-Fetch-Site": "cross-site"}
    r = client.put("/api/allowed", json={"macs": []}, headers=headers)
    assert r.status_code == 200


@pytest.mark.parametrize(
    "path",
    ["/api/clients", "/api/rules", "/api/log", "/api/blocked", "/api/allowed",
     "/api/engine/status"],
)
def test_api_reads_need_auth(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers=_auth()).status_code == 200


def test_healthz_is_the_only_public_route(client):
    r = client.get("/healthz")
    assert (r.status_code, r.json()) == (200, {"ok": True})
    assert client.get("/").status_code == 401


def test_logins_lock_out_after_repeated_failures(client):
    for _ in range(5):
        assert client.get("/", headers=_auth("nope")).status_code == 401
    r = client.get("/", headers=_auth("nope"))
    assert r.status_code == 429 and "Retry-After" in r.headers
    # a correct password is refused during the lockout too
    assert client.get("/", headers=_auth()).status_code == 429


def test_non_ascii_password_is_a_plain_401(client):
    assert client.get("/", headers=_auth("pässword")).status_code == 401


def test_security_headers_on_every_reply(client):
    h = client.get("/healthz").headers
    assert h["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["cache-control"] == "no-store"


def test_weak_passwords_are_refused():
    from app.web.auth import password_problem

    for bad in (None, "", "change_me", "short1", "Password"):
        assert password_problem(bad)
    assert password_problem("a-long-enough-pass") is None


def test_junk_mac_is_rejected(client):
    r = client.post("/api/action", json={"verb": "block", "mac": "<script>"},
                    headers=_auth())
    assert r.status_code == 400

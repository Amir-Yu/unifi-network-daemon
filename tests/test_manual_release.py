"""A manual Unblock from the dashboard counts as released manually: no
automation re-blocks the device, and the Blocked tab offers Re-block."""

import threading
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.host import Host
from app.engine import Engine
from app.extensions.blocked import make as make_blocked
from app.extensions.iphone_guard import IphoneGuardExtension
from app.extensions.rules import RulesExtension
from app.rules.yaml_rule import YamlRule
from app.state import State
from app.web.app import create_app
from tests.web_host import auth, build_host

X = "a2:11:22:33:44:55"  # an iPhone on a private address
IPHONE = {"mac": X, "dev_vendor": 320, "dev_cat": 44, "hostname": "x"}
HW = "00:11:22:33:44:55"


def _host(tmp_path, unblock_ok=True):
    client = MagicMock()
    client.block.return_value = True
    client.unblock.return_value = unblock_ok
    state = State(str(tmp_path / "s.json"))
    return Host(client=client, state=state, snapshot=MagicMock(), lock=threading.Lock())


def _engine(host, exts):
    return Engine(
        host.client, lambda: exts, host.state, MagicMock(), config={}, dry_run=False
    )


def test_dashboard_unblock_marks_released_and_guard_does_not_reblock(tmp_path):
    host = _host(tmp_path)
    blocked = make_blocked({"block_ttl_days": 7})
    engine = _engine(host, [blocked, IphoneGuardExtension()])
    engine.tick([IPHONE], True)  # the guard blocks the iPhone
    assert host.state.annotation(X)["by"] == "iphone-guard"
    host.client.block.reset_mock()

    assert blocked.handle(host, "unblock", {"mac": X}) == {"ok": True}
    assert host.state.is_released(X) and not host.state.is_blocked(X)
    assert host.state.annotation(X)["by"] == "iphone-guard"  # owner kept
    assert host.state.log[-1]["verb"] == "manual_unblock"
    engine.tick([IPHONE], True)
    engine.tick([IPHONE], True)
    host.client.block.assert_not_called()


def test_dashboard_unblock_of_a_rule_block_is_not_reblocked(tmp_path):
    host = _host(tmp_path)
    blocked = make_blocked({"block_ttl_days": 7})
    rule = RulesExtension(
        [YamlRule({"name": "c", "match": {"mac": HW}, "do": "block"})]
    )
    engine = _engine(host, [blocked, rule])
    engine.tick([{"mac": HW}], True)
    host.client.block.assert_called_once()
    blocked.handle(host, "unblock", {"mac": HW})
    engine.tick([{"mac": HW}], True)
    host.client.block.assert_called_once()  # still just the first block


def _cache(*macs):
    cache = MagicMock()
    cache.get.return_value = ([{"mac": m} for m in macs], None)
    return cache


def test_unblock_of_a_never_blocked_mac_records_nothing(tmp_path):
    host = _host(tmp_path)
    host.remote_blocked = _cache("aa:aa:aa:aa:aa:aa")
    host.snapshot.rows.return_value = [{"mac": HW, "blocked": False}]
    ext = make_blocked({"block_ttl_days": 7})
    assert ext.handle(host, "unblock", {"mac": HW}) == {"ok": True}
    host.client.unblock.assert_called_once_with(HW)
    assert host.state.annotation(HW) is None


def test_unblock_of_a_fresh_snapshot_block_is_released_manually(tmp_path):
    host = _host(tmp_path)
    host.snapshot.rows.return_value = [{"mac": HW, "blocked": True}]
    make_blocked({"block_ttl_days": 7}).handle(host, "unblock", {"mac": HW})
    a = host.state.annotation(HW)
    assert a["by"] == "manual" and a["released"] is True


def test_unblock_of_an_external_block_creates_a_released_manual_annotation(tmp_path):
    host = _host(tmp_path)
    host.remote_blocked = _cache(HW)
    assert host.state.annotation(HW) is None  # blocked only in UniFi
    make_blocked({"block_ttl_days": 7}).handle(host, "unblock", {"mac": HW})
    a = host.state.annotation(HW)
    assert a["by"] == "manual" and a["released"] is True and a["since"]
    assert host.state.is_released(HW)


def test_failed_unblock_leaves_state_unchanged(tmp_path):
    host = _host(tmp_path, unblock_ok=False)
    host.state.mark_blocked(X, "iphone-guard")
    before = dict(host.state.annotation(X))
    ext = make_blocked({"block_ttl_days": 7})
    assert ext.handle(host, "unblock", {"mac": X}) == {"ok": False}
    assert host.state.annotation(X) == before and host.state.is_blocked(X)
    host.remote_blocked = _cache(HW)
    ext.handle(host, "unblock", {"mac": HW})  # external, failed: no annotation
    assert host.state.annotation(HW) is None


def test_reblock_clears_released_and_stamps_manual(tmp_path):
    host = _host(tmp_path)
    ext = make_blocked({"block_ttl_days": 7})
    host.state.mark_blocked(X, "iphone-guard")
    ext.handle(host, "unblock", {"mac": X})
    assert ext.handle(host, "block", {"mac": X}) == {"ok": True}
    assert host.state.is_blocked(X) and not host.state.is_released(X)
    assert host.state.annotation(X)["by"] == "manual"


# --- the dashboard --------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    host = build_host(tmp_path, rows=[{"mac": HW, "hostname": "tv", "blocked": True}])
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host = host
    return c


def test_released_section_offers_reblock_and_clear(client):
    client.host.state.mark_blocked(X, "iphone-guard")
    r = client.post("/x/blocked/cmd/unblock", json={"mac": X})
    assert r.json() == {"ok": True}
    body = client.get("/x/blocked/tab").text
    assert "Released manually" in body and "Released manually in UniFi" not in body
    assert 'hx-post="/x/blocked/cmd/block"' in body
    assert f'hx-vals=\'{{"mac": "{X}"}}\'' in body
    assert ">Re-block<" in body
    assert 'title="Let automations manage it again"' in body

    r = client.post(
        "/x/blocked/cmd/block", json={"mac": X}, headers={"HX-Request": "true"}
    )
    assert r.json() == {"ok": True}
    assert client.host.state.is_blocked(X)
    assert ">Re-block<" not in client.get("/x/blocked/tab").text


def test_reblock_requires_auth(client):
    r = client.post(
        "/x/blocked/cmd/block", json={"mac": X}, headers={"Authorization": ""}
    )
    assert r.status_code == 401


def test_clients_badge_reads_released_manually(client):
    client.post("/x/blocked/cmd/unblock", json={"mac": HW})
    body = client.get("/x/clients/tab").text
    assert "Released manually" in body

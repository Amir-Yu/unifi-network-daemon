"""Block annotations: what the daemon blocked, by whom, and manual releases."""

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import app.extensions.blocked as blocked_pkg
from app.core.host import Host
from app.engine import Engine
from app.extensions.blocked import make as make_blocked
from app.extensions.iphone_guard import IphoneGuardExtension
from app.extensions.rules import RulesExtension
from app.rules import Context
from app.rules.yaml_rule import YamlRule
from app.state import State
from app.web.labels import verb_label
from tests.web_host import render_tab

X = "a2:11:22:33:44:55"  # an iPhone on a private address
IPHONE = {"mac": X, "dev_vendor": 320, "dev_cat": 44, "hostname": "x"}
HW = "00:11:22:33:44:55"


def _now():
    return datetime.now().replace(microsecond=0)


def make_engine(tmp_path, exts, config=None, dry_run=False):
    client = MagicMock()
    client.block.return_value = True
    client.unblock.return_value = True
    client.forget.return_value = True
    state = State(str(tmp_path / "s.json"))
    engine = Engine(
        client, lambda: exts, state, MagicMock(), config=config or {}, dry_run=dry_run
    )
    return engine, client, state


def _curfew(do, else_=None):
    spec = {"name": "curfew", "match": {"mac": HW}, "do": do}
    if else_:
        spec["else"] = else_
    return RulesExtension([YamlRule(spec)])


# --- the brief's cases ------------------------------------------------------


def test_manual_unblock_in_unifi_is_respected(tmp_path):
    engine, client, state = make_engine(
        tmp_path, [make_blocked({"block_ttl_days": 7}), IphoneGuardExtension()]
    )
    state.mark_blocked(X, "iphone-guard", at=_now() - timedelta(minutes=10))
    log = engine.tick([{**IPHONE, "blocked": False}], True)
    assert state.is_released(X) and not state.is_blocked(X)
    [entry] = [e for e in log if e["verb"] == "released"]
    assert (entry["ext"], entry["mac"]) == ("blocked", X)
    log = engine.tick([{**IPHONE, "blocked": False}], True)
    client.block.assert_not_called()
    assert not [e for e in log if e["mac"] == X and e["verb"] != "connected"]


def test_recent_block_within_grace_not_released(tmp_path):
    engine, _, state = make_engine(tmp_path, [make_blocked({"block_ttl_days": 7})])
    state.mark_blocked(X, "iphone-guard", at=_now() - timedelta(seconds=30))
    engine.tick([{**IPHONE, "blocked": False}], True)
    assert state.is_blocked(X) and not state.is_released(X)


def test_grace_is_twice_the_check_interval(tmp_path):
    engine, _, state = make_engine(
        tmp_path,
        [make_blocked({"block_ttl_days": 7})],
        config={"CHECK_INTERVAL": "300"},
    )
    state.mark_blocked(X, "iphone-guard", at=_now() - timedelta(minutes=9))
    engine.tick([{**IPHONE, "blocked": False}], True)
    assert state.is_blocked(X)  # 9 min < 2 x 5 min
    state.mark_blocked(X, "iphone-guard", at=_now() - timedelta(minutes=11))
    engine.tick([{**IPHONE, "blocked": False}], True)
    assert state.is_released(X)


def test_row_without_blocked_flag_or_blocked_true_is_not_released(tmp_path):
    engine, _, state = make_engine(tmp_path, [make_blocked({"block_ttl_days": 7})])
    state.mark_blocked(X, "iphone-guard", at=_now() - timedelta(hours=1))
    engine.tick([{"mac": X}, {"mac": HW, "blocked": True}], True)
    assert state.is_blocked(X)


def test_device_unifi_reports_blocked_is_not_blocked_again(tmp_path):
    engine, client, state = make_engine(
        tmp_path, [IphoneGuardExtension(), _curfew("block")]
    )
    log = engine.tick([{**IPHONE, "blocked": True}, {"mac": HW, "blocked": True}], True)
    client.block.assert_not_called()
    assert log == [] and state.blocked == {}


def test_rule_unblock_ignores_external_block(tmp_path):
    engine, client, state = make_engine(tmp_path, [_curfew("unblock")])
    engine.tick([{"mac": HW}], True)  # HW blocked in UniFi, no annotation
    client.unblock.assert_not_called()


def test_rule_unblock_ignores_blocks_made_by_others(tmp_path):
    engine, client, state = make_engine(tmp_path, [_curfew("unblock")])
    state.mark_blocked(HW, "manual")
    engine.tick([{"mac": HW}], True)
    client.unblock.assert_not_called()
    state.mark_blocked(HW, "rules")
    engine.tick([{"mac": HW}], True)
    client.unblock.assert_called_once_with(HW)
    assert state.annotation(HW) is None


def test_rule_unblock_releases_migrated_unknown_blocks(tmp_path):
    engine, client, state = make_engine(tmp_path, [_curfew("unblock")])
    state.mark_blocked(HW, "unknown")
    engine.tick([{"mac": HW}], True)
    client.unblock.assert_called_once_with(HW)


def test_clear_released_lets_rule_block_again(tmp_path):
    blocked = make_blocked({"block_ttl_days": 7})
    engine, client, state = make_engine(tmp_path, [_curfew("block")])
    state.mark_blocked(HW, "rules", at=_now() - timedelta(hours=1))
    state.mark_released(HW)
    engine.tick([{"mac": HW}], True)
    client.block.assert_not_called()
    host = Host(client=client, state=state, snapshot=MagicMock(), lock=threading.Lock())
    assert blocked.handle(host, "clear_released", {"mac": HW.upper()}) == {"ok": True}
    assert state.annotation(HW) is None
    assert state.log[-1]["verb"] == "released_cleared"
    engine.tick([{"mac": HW}], True)
    client.block.assert_called_once_with(HW)
    assert state.annotation(HW)["by"] == "rules"


def test_migration_from_list_format(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(
        json.dumps(
            {
                "extensions": {},
                "ui": {},
                "blocked": ["AA:BB", "cc:dd"],
                "blocked_at": {"aa:bb": "2026-12-01T10:00:00"},
            }
        )
    )
    before = _now()
    s = State(str(p))
    assert s.annotation("aa:bb") == {
        "since": datetime(2026, 12, 1, 10, 0),
        "by": "unknown",
        "released": False,
    }
    assert s.annotation("cc:dd")["since"] >= before  # no timestamp: clock starts now
    s.save()
    saved = json.loads(p.read_text())
    assert "blocked_at" not in saved
    assert saved["blocked"]["aa:bb"] == {
        "since": "2026-12-01T10:00:00",
        "by": "unknown",
        "released": False,
    }
    assert (tmp_path / "s.json.pre-extensions").exists()
    assert State(str(p)).annotation("aa:bb") == s.annotation("aa:bb")  # idempotent


def test_migration_from_mac_to_timestamp_dict(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(
        json.dumps(
            {"extensions": {}, "ui": {}, "blocked": {"AA:BB": "2026-12-01T10:00:00"}}
        )
    )
    assert State(str(p)).annotation("aa:bb") == {
        "since": datetime(2026, 12, 1, 10, 0),
        "by": "unknown",
        "released": False,
    }


def test_block_records_by_extension(tmp_path):
    engine, client, state = make_engine(tmp_path, [IphoneGuardExtension()])
    engine.tick([IPHONE], True)
    client.block.assert_called_once_with(X)
    assert state.annotation(X)["by"] == "iphone-guard"
    assert state.annotation(X)["released"] is False


# --- carry-forward findings -------------------------------------------------


def test_expiry_uses_ctx_now(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=datetime(2020, 1, 1))
    ext = make_blocked({"block_ttl_days": 7})
    early = Context(now=datetime(2020, 1, 5), state=state)
    late = Context(now=datetime(2020, 1, 9), state=state)
    assert ext.tick([], early) == []
    assert [a.verb for a in ext.tick([], late)] == ["expire"]


def test_failed_fetch_skips_expiry_and_reconcile(tmp_path):
    engine, client, state = make_engine(tmp_path, [make_blocked({"block_ttl_days": 7})])
    state.mark_blocked(X, "iphone-guard", at=_now() - timedelta(days=30))
    assert engine.tick([], False) == []
    client.unblock.assert_not_called()
    assert state.is_blocked(X)


def test_released_and_external_blocks_never_expire(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=datetime(2020, 1, 1))
    state.mark_released(X)
    ctx = Context(now=datetime(2021, 1, 1), state=state)
    assert make_blocked({"block_ttl_days": 7}).tick([], ctx) == []


def test_manual_actions_stamp_manual_and_override_release(tmp_path):
    client = MagicMock()
    state = State(str(tmp_path / "s.json"))
    host = Host(client=client, state=state, snapshot=MagicMock(), lock=threading.Lock())
    ext = make_blocked({"block_ttl_days": 7})
    state.mark_blocked(X, "iphone-guard")
    state.mark_released(X)
    ext.handle(host, "block", {"mac": X})
    assert state.annotation(X)["by"] == "manual"
    assert state.is_blocked(X) and not state.is_released(X)
    ext.handle(host, "unblock", {"mac": X})  # released manually, owner kept
    assert state.is_released(X) and state.annotation(X)["by"] == "manual"


def test_state_api(tmp_path):
    s = State(str(tmp_path / "s.json"))
    s.mark_blocked("AA:BB", "rules", at=datetime(2026, 1, 1))
    assert s.is_blocked("aa:bb") and not s.is_released("aa:bb")
    s.clear_released("aa:bb")  # not released: an active block is kept
    assert s.is_blocked("aa:bb")
    s.mark_released("AA:BB")
    assert not s.is_blocked("aa:bb") and s.is_released("aa:bb")
    s.mark_released("ee:ff")  # not annotated: nothing to release
    assert s.annotation("ee:ff") is None
    s.save()
    assert State(s.path).is_released("aa:bb")
    s.clear_released("aa:bb")
    assert s.annotation("aa:bb") is None


def test_host_clients_and_api_blocked_ignore_released(tmp_path):
    state = State(str(tmp_path / "s.json"))
    snap = MagicMock()
    snap.rows.return_value = [{"mac": X}, {"mac": HW}]
    host = Host(client=MagicMock(), state=state, snapshot=snap, lock=threading.Lock())
    state.mark_blocked(X, "iphone-guard")
    state.mark_blocked(HW, "rules")
    state.mark_released(HW)
    assert [r["blocked"] for r in host.clients()] == [True, False]


def test_blocked_tab_lists_released_with_clear_and_who_blocked(tmp_path):
    ext = make_blocked({"block_ttl_days": 7})
    ext.template_dir = Path(blocked_pkg.__file__).parent / "templates"
    state = State(str(tmp_path / "s.json"))
    host = Host(
        client=MagicMock(),
        state=state,
        snapshot=MagicMock(),
        lock=threading.Lock(),
        registry=MagicMock(),
    )
    host.registry.get.return_value = IphoneGuardExtension()
    state.mark_blocked(X, "iphone-guard")
    state.mark_blocked(HW, "manual")
    state.mark_released(HW)
    html = render_tab(ext, host)
    assert "iPhone Guard" in html and "Manual" in html
    assert "Released manually" in html and "/x/blocked/cmd/block" in html
    assert "/x/blocked/cmd/clear_released" in html
    assert ext.status_line(host) == "1 blocked"


def test_verb_labels():
    assert verb_label("released") == "Released manually in UniFi"
    assert verb_label("released_cleared") == "Release cleared"

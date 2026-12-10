import threading
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from jinja2 import Environment, FileSystemLoader

from tests.web_host import render_tab

import app.extensions.blocked as pkg
from app.core.host import Host
from app.engine import Engine
from app.extensions.base import Column, RowAction
from app.extensions.blocked import BlockedExtension, make
from app.rules import Action, Context
from app.state import State

RAND = "a2:11:22:33:44:55"
HW = "00:11:22:33:44:55"


def _ago(days):
    return datetime.now() - timedelta(days=days)


def make_engine(tmp_path, dry_run=False, ttl=7):
    client = MagicMock()
    client.unblock.return_value = True
    client.forget.return_value = True
    state = State(str(tmp_path / "s.json"))
    ext = make({"block_ttl_days": ttl})
    engine = Engine(
        client, lambda: [ext], state, MagicMock(), config={}, dry_run=dry_run
    )
    return engine, client, state


def make_host(tmp_path, ttl=7):
    client = MagicMock()
    client.block.return_value = True
    client.unblock.return_value = True
    state = State(str(tmp_path / "s.json"))
    host = Host(client=client, state=state, snapshot=MagicMock(), lock=threading.Lock())
    return make({"block_ttl_days": ttl}), host


def _ctx(state, dry_run=False):
    return Context(now=datetime.now(), state=state, dry_run=dry_run)


# --- identity and settings ------------------------------------------------


def test_identity_and_ttl_default_from_deps(tmp_path):
    ext = make({"block_ttl_days": 5})
    assert (ext.id, ext.name, ext.core, ext.order) == ("blocked", "Blocked", True, 20)
    [field] = ext.settings
    assert (field.key, field.type, field.default, field.min) == (
        "ttl_days",
        "number",
        5,
        0,
    )
    assert field.label == "Forget blocks on randomized MACs after (days)"
    assert ext.ttl_days(State(str(tmp_path / "s.json"))) == 5


def test_ttl_setting_rejects_negative():
    [field] = make({"block_ttl_days": 7}).settings
    for bad in (-1, "abc", None, float("nan")):
        with pytest.raises(ValueError):
            field.coerce(bad)
    assert field.coerce("3") == 3 and field.coerce(0) == 0


# --- tick: what is due ----------------------------------------------------


def test_tick_emits_expire_for_due_randomized_macs_oldest_first(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked("a2:00:00:00:00:01", "manual", at=_ago(8))
    state.mark_blocked("a2:00:00:00:00:02", "manual", at=_ago(20))
    state.mark_blocked(HW, "manual", at=_ago(90))  # hardware: never
    state.mark_blocked("a2:00:00:00:00:03", "manual", at=_ago(2))  # fresh
    actions = make({"block_ttl_days": 7}).tick([], _ctx(state))
    assert [(a.verb, a.mac) for a in actions] == [
        ("expire", "a2:00:00:00:00:02"),
        ("expire", "a2:00:00:00:00:01"),
    ]
    since = state.blocked_since("a2:00:00:00:00:02")
    assert actions[0].message == (
        f"block on randomized MAC expired (blocked {since:%Y-%m-%d})"
    )


def test_tick_caps_at_ten(tmp_path):
    state = State(str(tmp_path / "s.json"))
    for i in range(12):
        state.mark_blocked(f"a2:00:00:00:00:{i:02x}", "manual", at=_ago(30))
    assert len(make({"block_ttl_days": 7}).tick([], _ctx(state))) == 10


def test_expiry_off_in_dry_run(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(RAND, "manual", at=_ago(30))
    assert make({"block_ttl_days": 7}).tick([], _ctx(state, dry_run=True)) == []


def test_expiry_off_when_ttl_is_zero(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(RAND, "manual", at=_ago(30))
    assert make({"block_ttl_days": 0}).tick([], _ctx(state)) == []
    state.set_ext_setting("blocked", "ttl_days", 1)  # the setting wins
    assert len(make({"block_ttl_days": 0}).tick([], _ctx(state))) == 1


# --- engine + extension (ported from tests/test_engine.py) ---------------


def test_expired_randomized_block_is_unblocked_and_forgotten(tmp_path):
    engine, client, state = make_engine(tmp_path)
    state.mark_blocked(RAND, "manual", at=_ago(8))
    log = engine.tick([], True)
    client.unblock.assert_called_once_with(RAND)
    client.forget.assert_called_once_with(RAND)
    assert not state.is_blocked(RAND)
    assert [e["verb"] for e in log] == ["expire_unblock"]
    assert log[0]["message"].endswith("; client forgotten")
    assert (log[0]["ext"], log[0]["rule"]) == ("blocked", "expiry")


def test_fresh_randomized_block_is_kept(tmp_path):
    engine, client, state = make_engine(tmp_path)
    state.mark_blocked(RAND, "manual", at=_ago(2))
    engine.tick([], True)
    client.unblock.assert_not_called()
    assert state.is_blocked(RAND)


def test_burned_in_mac_block_never_expires(tmp_path):
    """A real hardware address (curfew rule, manual block) is not throwaway."""
    engine, client, state = make_engine(tmp_path)
    state.mark_blocked(HW, "manual", at=_ago(90))
    engine.tick([], True)
    client.unblock.assert_not_called()
    assert state.is_blocked(HW)


def test_expiry_is_rate_limited_per_tick(tmp_path):
    """Don't fire 140 unblock-sta commands at the controller in one burst."""
    engine, client, state = make_engine(tmp_path)
    for i in range(14):
        state.mark_blocked(f"a2:00:00:00:00:{i:02x}", "manual", at=_ago(30))
    engine.tick([], True)
    assert client.unblock.call_count == 10
    engine.tick([], True)
    assert client.unblock.call_count == 14
    assert state.blocked == {}


def test_failed_expiry_unblock_keeps_state(tmp_path):
    engine, client, state = make_engine(tmp_path)
    client.unblock.return_value = False
    state.mark_blocked(RAND, "manual", at=_ago(8))
    log = engine.tick([], True)
    assert state.is_blocked(RAND)
    assert [e["verb"] for e in log] == ["expire_unblock_failed"]


def test_expiry_disabled_and_dry_run_do_nothing(tmp_path):
    for kwargs in ({"ttl": 0}, {"dry_run": True}):
        engine, client, state = make_engine(tmp_path, **kwargs)
        state.mark_blocked(RAND, "manual", at=_ago(30))
        assert engine.tick([], True) == []
        client.unblock.assert_not_called()
        assert state.is_blocked(RAND)


def test_expiry_does_not_forget_a_client_that_is_online(tmp_path):
    """Forgetting an online client is pointless: UniFi re-adds it at once."""
    engine, client, state = make_engine(tmp_path)
    state.mark_blocked(RAND, "manual", at=_ago(8))
    log = engine.tick([{"mac": RAND.upper()}], True)
    client.unblock.assert_called_once()
    client.forget.assert_not_called()
    assert log[0]["message"].endswith("; online, not forgotten")


def test_failed_forget_still_completes_the_expiry(tmp_path):
    engine, client, state = make_engine(tmp_path)
    client.forget.return_value = False
    state.mark_blocked(RAND, "manual", at=_ago(8))
    log = engine.tick([], True)
    assert not state.is_blocked(RAND)  # block is lifted anyway
    assert [e["verb"] for e in log] == ["expire_unblock"]
    assert log[0]["message"].endswith("; forget failed")


def test_failed_unblock_does_not_forget(tmp_path):
    engine, client, state = make_engine(tmp_path)
    client.unblock.return_value = False
    state.mark_blocked(RAND, "manual", at=_ago(8))
    engine.tick([], True)
    client.forget.assert_not_called()


def test_engine_ignores_expire_for_a_mac_no_longer_blocked(tmp_path):
    client = MagicMock()
    state = State(str(tmp_path / "s.json"))

    class Stub(BlockedExtension):
        def tick(self, clients, ctx):
            return [Action("expire", RAND, "x")]

    engine = Engine(
        client, lambda: [Stub(7)], state, MagicMock(), config={}, dry_run=False
    )
    assert engine.tick([], True) == []
    client.unblock.assert_not_called()


# --- manual block / unblock ----------------------------------------------


def test_manual_block_logs_ext_blocked(tmp_path):
    ext, host = make_host(tmp_path)
    assert ext.handle(host, "block", {"mac": "AA:BB:CC:DD:EE:01"}) == {"ok": True}
    host.client.block.assert_called_once_with("aa:bb:cc:dd:ee:01")
    assert host.state.is_blocked("aa:bb:cc:dd:ee:01")
    entry = host.state.log[-1]
    assert (entry["verb"], entry["ext"], entry["rule"], entry["mac"]) == (
        "manual_block",
        "blocked",
        "manual",
        "aa:bb:cc:dd:ee:01",
    )
    assert State(host.state.path).is_blocked("aa:bb:cc:dd:ee:01")  # persisted


def test_manual_unblock_logs_ext_blocked(tmp_path):
    ext, host = make_host(tmp_path)
    host.state.mark_blocked("aa:bb:cc:dd:ee:01", "manual")
    assert ext.handle(host, "unblock", {"mac": "aa:bb:cc:dd:ee:01"}) == {"ok": True}
    host.client.unblock.assert_called_once_with("aa:bb:cc:dd:ee:01")
    assert not host.state.is_blocked("aa:bb:cc:dd:ee:01")
    assert (host.state.log[-1]["verb"], host.state.log[-1]["ext"]) == (
        "manual_unblock",
        "blocked",
    )


def test_manual_change_and_save_happen_under_the_lock(tmp_path):
    ext, host = make_host(tmp_path)
    held = []
    host.client.block.side_effect = lambda mac: held.append(host.lock.locked()) or True
    real_save = host.state.save
    host.state.save = lambda: (held.append(host.lock.locked()), real_save())
    ext.handle(host, "block", {"mac": "aa:bb:cc:dd:ee:01"})
    assert held == [True, True]


def test_handle_rejects_missing_mac_and_unknown_command(tmp_path):
    from app.extensions.base import UnknownCommand

    ext, host = make_host(tmp_path)
    with pytest.raises(ValueError):
        ext.handle(host, "block", {})
    with pytest.raises(UnknownCommand):
        ext.handle(host, "nope", {"mac": "aa:bb:cc:dd:ee:01"})


# --- contributions --------------------------------------------------------


def test_rows_newest_first_with_expiry(tmp_path):
    ext, host = make_host(tmp_path, ttl=7)
    t = datetime(2026, 12, 1, 10, 0)
    host.state.mark_blocked(RAND, "manual", at=t)
    host.state.mark_blocked(HW, "rules", at=t + timedelta(days=1))
    host.state.device_names[HW] = "Kid PC"
    rows = ext.rows(host)
    assert [r["mac"] for r in rows] == [HW, RAND]
    assert rows[0] == {
        "mac": HW,
        "name": "Kid PC",
        "randomized": False,
        "since": t + timedelta(days=1),
        "expires": None,
        "by": "rules",
        "released": False,
    }
    assert rows[1]["expires"] == t + timedelta(days=7)
    host.state.set_ext_setting("blocked", "ttl_days", 0)
    assert all(r["expires"] is None for r in ext.rows(host))


def test_columns_actions_and_status(tmp_path):
    ext, host = make_host(tmp_path)
    assert [(c.key, c.label) for c in ext.client_columns(host)] == [
        ("blocked", "Blocked"),
        ("expires", "Expires"),
    ]
    assert all(isinstance(c, Column) for c in ext.client_columns(host))
    host.state.mark_blocked("aa:bb:cc:dd:ee:01", "manual")
    assert ext.row_actions(host, {"mac": "AA:BB:CC:DD:EE:01"}) == [RowAction("Unblock", "unblock")]
    assert ext.row_actions(host, {"mac": "cc:dd"}) == [RowAction("Block", "block")]
    assert ext.status_line(host) == "1 blocked"


def _env():
    return Environment(
        loader=FileSystemLoader(Path(pkg.__file__).parent / "templates"),
        autoescape=True,
    )


def test_tab_template_renders(tmp_path):
    ext, host = make_host(tmp_path)
    host.state.mark_blocked(RAND, "manual", at=_ago(1))
    host.state.device_names[RAND] = "<b>Phone</b>"
    host.state.add_log(
        {
            "ts": "t",
            "verb": "expire_unblock",
            "mac": "x",
            "message": "m",
            "rule": "expiry",
            "ext": "blocked",
        }
    )
    ext.template_dir = Path(pkg.__file__).parent / "templates"
    html = render_tab(ext, host)
    assert RAND in html and "randomized" in html and "expire_unblock" in html
    assert "&lt;b&gt;Phone&lt;/b&gt;" in html and "<b>Phone" not in html
    assert 'value="7"' in html


def test_column_templates_render(tmp_path):
    ext, host = make_host(tmp_path)
    host.registry = MagicMock()
    host.registry.get.return_value = ext
    host.state.mark_blocked(RAND, "manual", at=datetime(2026, 12, 1, 10, 0))
    env = _env()
    blocked = env.get_template("col_blocked.html").render(c={"mac": RAND}, host=host)
    assert "2026-12-01" in blocked
    assert (
        env.get_template("col_blocked.html").render(c={"mac": HW}, host=host).strip()
        == ""
    )
    expires = env.get_template("col_expires.html").render(c={"mac": RAND}, host=host)
    assert "2026-12-08" in expires

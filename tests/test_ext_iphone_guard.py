import threading
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from app.core.host import Host
from app.extensions.base import RowAction
from app.extensions.iphone_guard import IphoneGuardExtension, make
from app.rules import Context
from app.state import State

ALLOWED = "00:11:22:33:44:55"


def make_ctx(tmp_path, allowed=(ALLOWED,)):
    state = State(str(tmp_path / "s.json"))
    state.set_ext_setting("iphone-guard", "allowed_iphones", list(allowed))
    return Context(now=datetime(2026, 7, 9, 12, 0), state=state)


def tick(clients, ctx):
    return IphoneGuardExtension().tick(clients, ctx)


def make_host(tmp_path, allowed=()):
    state = State(str(tmp_path / "s.json"))
    state.set_ext_setting("iphone-guard", "allowed_iphones", list(allowed))
    return Host(
        client=MagicMock(), state=state, snapshot=MagicMock(), lock=threading.Lock()
    )


def test_identity():
    ext = make({})
    assert (ext.id, ext.name, ext.order) == ("iphone-guard", "iPhone Guard", 40)
    assert [f.key for f in ext.settings] == ["allowed_iphones"]
    assert ext.settings[0].type == "mac_list"
    assert ext.settings[0].label == "Allowed iPhones"


def test_blocks_unknown_iphone_only(tmp_path):
    clients = [
        {"mac": ALLOWED, "model": "iPhone", "os_name": "iOS"},  # allowed
        {
            "mac": "de:ad:be:ef:00:11",
            "model": "iPhone",
            "os_name": "iOS",
        },  # unknown iphone
        {
            "mac": "a2:11:22:33:44:55",
            "model": "",
            "os_name": "",
        },  # randomized, unknown type
        {"mac": "00:aa:bb:cc:dd:ee", "model": "Thermostat", "os_name": ""},  # ignore
    ]
    blocked = [a.mac for a in tick(clients, make_ctx(tmp_path)) if a.verb == "block"]
    assert "de:ad:be:ef:00:11" in blocked
    assert "a2:11:22:33:44:55" not in blocked  # randomized alone is not an iPhone
    assert ALLOWED not in blocked  # whitelisted
    assert "00:aa:bb:cc:dd:ee" not in blocked  # not an iphone


def test_allowed_list_is_case_insensitive(tmp_path):
    clients = [{"mac": "DE:AD:BE:EF:00:11", "model": "iPhone"}]
    ctx = make_ctx(tmp_path, allowed=["De:Ad:bE:eF:00:11"])
    assert tick(clients, ctx) == []


def test_survives_real_controller_field_types(tmp_path):
    """UniFi 10.x returns os_name as an int enum and model as None."""
    clients = [
        {
            "mac": "7e:d6:8b:11:22:33",
            "model": None,
            "os_name": 24,
            "hostname": "iPhone-Sharon",
        },
        {
            "mac": "34:97:f6:11:22:33",
            "model": None,
            "os_name": None,
            "hostname": "Daphile Server",
        },
    ]
    actions = tick(clients, make_ctx(tmp_path))  # must not raise
    blocked = [a.mac for a in actions if a.verb == "block"]
    assert "34:97:f6:11:22:33" not in blocked  # plain server, untouched


def test_detects_iphone_by_hostname_when_model_is_none(tmp_path):
    """model/os_name are useless on real data; hostname is the usable signal."""
    clients = [
        {
            "mac": "4c:e6:c0:11:22:33",
            "model": None,
            "os_name": 24,
            "hostname": "iPhone-Ofek",
        }
    ]
    actions = tick(clients, make_ctx(tmp_path))
    assert "4c:e6:c0:11:22:33" in [a.mac for a in actions if a.verb == "block"]


def test_randomized_mac_alone_is_not_enough(tmp_path):
    """Macs, routers and IoT use randomized MACs too — only iPhones qualify."""
    clients = [
        {
            "mac": "9a:77:f9:00:00:02",
            "model": None,
            "os_name": None,
            "hostname": "Mac",
        },  # randomized, not an iPhone
        {
            "mac": "22:54:6e:00:00:03",
            "model": None,
            "os_name": None,
            "hostname": "openwrt-box",
        },  # randomized, the daemon's own host
    ]
    assert [a for a in tick(clients, make_ctx(tmp_path)) if a.verb == "block"] == []


def test_mis_fingerprinted_non_apple_device_is_not_blocked(tmp_path):
    """Live misdetection: UniFi labelled a wired server and Espressif boards
    as dev_id 5113 ("iPhone"). Burned-in, non-Apple MACs must be left alone."""
    clients = [
        {
            "mac": "00:e2:69:00:00:05",
            "hostname": "homeassistant.local",
            "oui": "",
            "dev_id": 5113,
            "dev_vendor": 320,
            "dev_cat": 44,
            "os_name": 24,
        },
        {
            "mac": "10:52:1c:00:00:04",
            "hostname": "shellyswitch25-10521C000004",
            "oui": "Espressif Inc.",
            "dev_id": 5113,
            "dev_vendor": 320,
            "dev_cat": 44,
            "os_name": 24,
        },
    ]
    assert tick(clients, make_ctx(tmp_path)) == []


def test_fingerprinted_iphone_on_private_mac_is_blocked(tmp_path):
    clients = [
        {
            "mac": "7e:d6:8b:11:22:33",
            "oui": "",
            "dev_id": 5113,
            "dev_vendor": 320,
            "dev_cat": 44,
        }
    ]
    actions = tick(clients, make_ctx(tmp_path))
    assert [a.mac for a in actions if a.verb == "block"] == ["7e:d6:8b:11:22:33"]


def test_emits_report_notify_and_block(tmp_path):
    clients = [{"mac": "de:ad:be:ef:00:11", "model": "iPhone", "os_name": "iOS"}]
    actions = tick(clients, make_ctx(tmp_path))
    assert sorted(a.verb for a in actions) == ["block", "notify", "report"]
    report = next(a for a in actions if a.verb == "report")
    assert "de:ad:be:ef:00:11" in report.message


def test_already_blocked_device_is_not_re_reported_every_tick(tmp_path):
    """Live log showed report+notify for the same 3 MACs every 30s."""
    ctx = make_ctx(tmp_path)
    ctx.state.mark_blocked("de:ad:be:ef:00:11", "manual")
    clients = [{"mac": "de:ad:be:ef:00:11", "model": "iPhone", "os_name": "iOS"}]
    assert tick(clients, ctx) == []


def test_no_allowed_setting_blocks_every_iphone(tmp_path):
    ctx = Context(now=datetime(2026, 7, 9), state=State(str(tmp_path / "s.json")))
    clients = [{"mac": ALLOWED, "model": "iPhone"}]
    assert [a.verb for a in tick(clients, ctx)].count("block") == 1


def test_watches_the_allowed_list(tmp_path):
    ctx = make_ctx(tmp_path, allowed=["AA:BB:CC:DD:EE:01"])
    assert IphoneGuardExtension().watches(ctx) == ["aa:bb:cc:dd:ee:01"]


def test_iphone_guard_allow_command_adds_mac(tmp_path):
    host = make_host(tmp_path, allowed=[ALLOWED])
    ext = IphoneGuardExtension()
    out = ext.handle(host, "allow", {"mac": " DE:AD:BE:EF:00:11 "})
    assert out == {"allowed": [ALLOWED, "de:ad:be:ef:00:11"]}
    ext.handle(host, "allow", {"mac": "de:ad:be:ef:00:11"})  # no duplicate
    saved = State(host.state.path)
    assert saved.ext_setting("iphone-guard", "allowed_iphones") == [
        ALLOWED,
        "de:ad:be:ef:00:11",
    ]
    with pytest.raises(ValueError):
        ext.handle(host, "allow", {"mac": "  "})


@pytest.mark.parametrize(
    "bad", ["aa:bb", "zz:zz:zz:zz:zz:zz", "aa-bb-cc-dd-ee-ff", "aa:bb:cc:dd:ee:ff:00", None, 5]
)
def test_allow_rejects_malformed_mac(tmp_path, bad):
    host = make_host(tmp_path)
    with pytest.raises(ValueError):
        IphoneGuardExtension().handle(host, "allow", {"mac": bad})
    assert host.state.ext_setting("iphone-guard", "allowed_iphones") == []


def test_allow_changes_state_under_the_lock(tmp_path):
    host = make_host(tmp_path)
    held = []
    real = host.state.set_ext_setting
    host.state.set_ext_setting = lambda *a: held.append(host.lock.locked()) or real(*a)
    IphoneGuardExtension().handle(host, "allow", {"mac": "AA:BB:CC:DD:EE:0F"})
    assert held == [True] and not host.lock.locked()


def test_iphone_guard_unknown_command_raises(tmp_path):
    from app.extensions.base import UnknownCommand

    with pytest.raises(UnknownCommand):
        IphoneGuardExtension().handle(make_host(tmp_path), "nope", {})


def test_iphone_guard_row_action_only_for_unallowed_iphones(tmp_path):
    host = make_host(tmp_path, allowed=[ALLOWED])
    ext = IphoneGuardExtension()
    unknown = {"mac": "DE:AD:BE:EF:00:11", "model": "iPhone"}
    allowed = {"mac": ALLOWED.upper(), "model": "iPhone"}
    laptop = {"mac": "00:aa:bb:cc:dd:ee", "hostname": "Laptop"}
    assert ext.row_actions(host, unknown) == [RowAction("Allow", "allow")]
    assert ext.row_actions(host, allowed) == []
    assert ext.row_actions(host, laptop) == []


def test_badge_marks_allowed_macs(tmp_path):
    host = make_host(tmp_path, allowed=[ALLOWED])
    ext = IphoneGuardExtension()
    assert ext.badges(host, {"mac": ALLOWED.upper()}) == ["allowed iPhone"]
    assert ext.badges(host, {"mac": "de:ad:be:ef:00:11"}) == []


def test_status_line_counts_allowed(tmp_path):
    host = make_host(tmp_path, allowed=[ALLOWED, "aa:bb:cc:dd:ee:01"])
    assert IphoneGuardExtension().status_line(host) == "2 iPhones allowed"


def test_tab_context_has_roster_and_full_history(tmp_path):
    host = make_host(tmp_path, allowed=["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"])
    host.snapshot.rows.return_value = [
        {"mac": "AA:BB:CC:DD:EE:01", "name": "iPhone-Alex"}
    ]
    host.state.add_log({"rule": "iphone-guard", "ext": "iphone-guard", "mac": "x"})
    host.state.add_log({"rule": "kids", "ext": "rules", "mac": "y"})
    ctx = IphoneGuardExtension().tab_context(host, {})
    roster = {w["mac"]: w for w in ctx["watched"]}
    assert roster["aa:bb:cc:dd:ee:01"] == {
        "mac": "aa:bb:cc:dd:ee:01",
        "name": "iPhone-Alex",
        "online": True,
    }
    assert roster["aa:bb:cc:dd:ee:02"]["online"] is False
    assert [e["mac"] for e in ctx["log"]] == ["x"]
    assert ctx["allowed"] == ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"]


def test_tab_template_renders(tmp_path):
    from pathlib import Path
    from tests.web_host import render_tab
    import app.extensions.iphone_guard as pkg

    host = make_host(tmp_path, allowed=["aa:bb:cc:dd:ee:01"])
    host.snapshot.rows.return_value = []
    ext = IphoneGuardExtension()
    ext.template_dir = Path(pkg.__file__).parent / "templates"
    html = render_tab(ext, host)
    assert "aa:bb:cc:dd:ee:01" in html and "offline" in html

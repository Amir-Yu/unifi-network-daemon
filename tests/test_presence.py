from unittest.mock import MagicMock
from app.engine import Engine
from app.extensions.base import Extension
from app.extensions.iphone_guard import IphoneGuardExtension
from app.extensions.registry import Registry
from app.state import State


class WatchExt(Extension):
    """An extension that opts into presence tracking for a fixed set of MACs."""
    name = "Watch"

    def __init__(self, ext_id, macs):
        self.id = ext_id
        self._macs = macs

    def watches(self, ctx):
        return self._macs


class SilentExt(Extension):
    """An extension that does not opt in — must produce no presence entries."""
    id = "silent"
    name = "Silent"


def make_engine(tmp_path, clients, exts):
    client = MagicMock()
    client.get_clients.return_value = clients
    client.get_clients_checked.side_effect = \
        lambda: (client.get_clients.return_value, True)
    state = State(str(tmp_path / "s.json"))
    registry = Registry(exts, state)
    engine = Engine(client, registry.enabled, state, MagicMock(), {}, dry_run=False)
    return engine, client, state


def dev(mac, name):
    return {"mac": mac, "hostname": name, "name": name}


def test_first_sight_logs_connected(tmp_path):
    engine, _, _ = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])])
    joins = [e for e in engine.tick() if e["verb"] == "connected"]
    assert len(joins) == 1
    assert joins[0]["mac"] == "aa:bb:cc:dd:ee:01"
    assert "iPhone-Alex" in joins[0]["message"]


def test_presence_is_attributed_to_the_watching_extension(tmp_path):
    """Entries must carry the extension id so they land in its tab."""
    engine, _, _ = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])])
    assert {(e["ext"], e["rule"]) for e in engine.tick()} == \
        {("iphone-guard", "iphone-guard")}


def test_two_extensions_track_their_own_domains(tmp_path):
    """Adding a second script must not disturb the first one's zone."""
    engine, _, _ = make_engine(
        tmp_path,
        [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex"), dev("bb:bb:bb:bb:bb:bb", "Laptop")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"]),
         WatchExt("laptop-watch", ["bb:bb:bb:bb:bb:bb"])],
    )
    log = engine.tick()
    by_rule = {e["rule"]: e["mac"] for e in log if e["verb"] == "connected"}
    assert by_rule == {"iphone-guard": "aa:bb:cc:dd:ee:01",
                       "laptop-watch": "bb:bb:bb:bb:bb:bb"}


def test_extension_without_watches_produces_nothing(tmp_path):
    engine, _, _ = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")], [SilentExt()])
    assert engine.tick() == []


def test_disabled_extension_is_not_tracked(tmp_path):
    engine, _, state = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])])
    state.set_ext_enabled("iphone-guard", False)
    assert engine.tick() == []


def test_still_present_does_not_relog(tmp_path):
    engine, _, _ = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])])
    engine.tick()
    assert [e for e in engine.tick() if e["verb"] == "connected"] == []


def test_disappearance_logs_disconnected(tmp_path):
    engine, client, _ = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])])
    engine.tick()
    client.get_clients.return_value = []
    left = [e for e in engine.tick() if e["verb"] == "disconnected"]
    assert len(left) == 1
    assert left[0]["rule"] == "iphone-guard"
    assert left[0]["ext"] == "iphone-guard"


def test_offline_device_keeps_last_known_name(tmp_path):
    engine, client, _ = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])])
    engine.tick()
    client.get_clients.return_value = []
    left = [e for e in engine.tick() if e["verb"] == "disconnected"][0]
    assert "iPhone-Alex" in left["message"]


def test_presence_survives_restart(tmp_path):
    exts = [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])]
    clients = [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")]
    engine, _, state = make_engine(tmp_path, clients, exts)
    engine.tick()
    state.save()
    engine2, _, _ = make_engine(tmp_path, clients, exts)
    assert [e for e in engine2.tick() if e["verb"] == "connected"] == []


def test_empty_fetch_does_not_mass_disconnect(tmp_path):
    """A failed API call returns [] — must not report everyone as gone."""
    engine, client, _ = make_engine(
        tmp_path, [dev("aa:bb:cc:dd:ee:01", "iPhone-Alex")],
        [WatchExt("iphone-guard", ["aa:bb:cc:dd:ee:01"])])
    engine.tick()
    client.get_clients.return_value = []
    assert [e for e in engine.tick(fetch_ok=False)
            if e["verb"] == "disconnected"] == []


def test_presence_keyed_by_extension_id(tmp_path):
    engine, _, state = make_engine(
        tmp_path, [dev("AA:BB:CC:DD:EE:01", "iPhone-Alex")],
        [IphoneGuardExtension()])
    state.set_ext_setting("iphone-guard", "allowed_iphones", ["aa:bb:cc:dd:ee:01"])
    log = engine.tick()
    assert state.present == {"iphone-guard": {"aa:bb:cc:dd:ee:01"}}
    assert [(e["ext"], e["rule"], e["verb"]) for e in log] == \
        [("iphone-guard", "iphone-guard", "connected")]

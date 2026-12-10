import threading
from unittest.mock import MagicMock

import pytest

from app.core.host import Host
from app.extensions.base import UnknownCommand
from app.extensions.clients import ClientsExtension, make
from app.state import State


def make_host(tmp_path):
    client = MagicMock()
    client.kick.return_value = True
    state = State(str(tmp_path / "s.json"))
    return Host(client=client, state=state, snapshot=MagicMock(), lock=threading.Lock())


def test_identity():
    ext = make({})
    assert (ext.id, ext.name, ext.core, ext.order) == ("clients", "Clients", True, 10)
    assert ext.tab_template == "clients/tab.html"


def test_kick_runs_for_real_and_logs_under_clients(tmp_path):
    host = make_host(tmp_path)
    held = []
    host.client.kick.side_effect = lambda mac: held.append(host.lock.locked()) or True
    assert ClientsExtension().handle(host, "kick", {"mac": " AA:BB:CC:DD:EE:01 "}) == {"ok": True}
    host.client.kick.assert_called_once_with("aa:bb:cc:dd:ee:01")
    assert held == [True]  # controller call and log both under the lock
    entry = State(host.state.path).log[-1]
    assert (entry["verb"], entry["mac"], entry["ext"], entry["rule"]) == (
        "manual_kick",
        "aa:bb:cc:dd:ee:01",
        "clients",
        "manual",
    )


@pytest.mark.parametrize("mac", [None, "", "  ", 5])
def test_kick_rejects_missing_mac(tmp_path, mac):
    host = make_host(tmp_path)
    with pytest.raises(ValueError):
        ClientsExtension().handle(host, "kick", {"mac": mac})
    host.client.kick.assert_not_called()


def test_unknown_command(tmp_path):
    with pytest.raises(UnknownCommand):
        ClientsExtension().handle(make_host(tmp_path), "nope", {})


def test_tab_context_reads_the_snapshot(tmp_path):
    from tests.web_host import build_host

    host = build_host(tmp_path, rows=[{"mac": "AA:BB:CC:DD:EE:01", "hostname": "h"}])
    host.state.mark_blocked("aa:bb:cc:dd:ee:01", "manual")
    ctx = ClientsExtension().tab_context(host, {})
    assert set(ctx) >= {"groups", "columns", "view", "status", "collapsed"}
    (group,) = ctx["groups"]
    (row,) = group["rows"]
    assert row["mac"] == "aa:bb:cc:dd:ee:01" and row["c"]["blocked"] is True
    assert row["name"] == "h" and row["named"] is False
    assert {
        "ext": "blocked",
        "label": "Unblock",
        "command": "unblock",
        "confirm": None,
    } in row["actions"]
    assert ctx["status"]["ok"] is True
    host.client.get_clients_checked.assert_not_called()


def test_kick_is_a_row_action(tmp_path):
    host = make_host(tmp_path)
    assert [a.command for a in ClientsExtension().row_actions(host, {})] == ["kick"]

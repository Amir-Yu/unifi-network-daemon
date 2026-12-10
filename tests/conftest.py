import pytest
from datetime import datetime
from app.state import State
from app.rules import Context


@pytest.fixture
def clients():
    return [
        {"mac": "aa:bb:cc:dd:ee:ff", "hostname": "kids-ipad",
         "model": "iPad", "os_name": "iOS", "network": "LAN",
         "rx_bytes": 1000, "tx_bytes": 500, "signal": -55},
        {"mac": "a2:11:22:33:44:55", "hostname": "unknown-phone",
         "model": "", "os_name": "", "network": "Guest",
         "rx_bytes": 9_000_000_000, "tx_bytes": 100, "signal": -80},
        {"mac": "00:11:22:33:44:55", "hostname": "my-iphone",
         "model": "iPhone", "os_name": "iOS", "network": "LAN",
         "rx_bytes": 200, "tx_bytes": 200, "signal": -40},
    ]


@pytest.fixture
def ctx(tmp_path):
    return Context(
        now=datetime(2026, 7, 9, 23, 30),
        state=State(str(tmp_path / "state.json")),
        config={"named_lists": {"allowed_iphones": ["00:11:22:33:44:55"]}},
    )


# --- strict no-network guard ----------------------------------------------


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "allow_network: let this test use the real network layer"
    )


@pytest.fixture(autouse=True)
def _network_calls(request, monkeypatch):
    """Record any attempt to reach a network; fail the test if one happens.

    Raising alone is not enough (code under test may swallow exceptions), so
    the calls are also asserted empty at teardown. A test's own monkeypatch or
    mock.patch of the same names replaces this recorder, so tests that fake
    `requests` themselves keep working. Opt out with @pytest.mark.allow_network.
    """
    if request.node.get_closest_marker("allow_network"):
        yield None
        return
    import socket

    import requests

    calls = []

    def recorder(name):
        def refuse(*args, **kwargs):
            calls.append((name, args, kwargs))
            raise AssertionError(f"test tried to reach the network: {name}{args}")

        return refuse

    for name in ("request", "get", "post", "put", "delete"):
        monkeypatch.setattr(requests, name, recorder(f"requests.{name}"))
    monkeypatch.setattr(socket, "create_connection", recorder("socket.create_connection"))
    yield calls
    assert calls == [], f"network attempted: {calls}"


@pytest.fixture(autouse=True)
def _fresh_login_failures():
    from app.web import auth

    auth._failures.clear()
    yield
    auth._failures.clear()

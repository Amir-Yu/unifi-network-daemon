"""The autouse guard in conftest.py records any attempt to leave the process."""

import socket

import pytest
import requests


def test_guard_blocks_requests_and_sockets(_network_calls):
    with pytest.raises(AssertionError):
        requests.get("http://192.0.2.1/")
    with pytest.raises(AssertionError):
        socket.create_connection(("192.0.2.1", 80))
    assert len(_network_calls) == 2
    _network_calls.clear()  # the point of this test; keep teardown green


@pytest.mark.allow_network
def test_opt_out_leaves_requests_untouched(_network_calls):
    assert _network_calls is None
    assert requests.get.__module__ != "tests.conftest"

"""UniFi's own blocked list: the client call, the cache, the runner and reconcile."""

import json
import threading
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from app.core.remote_blocked import RemoteBlockedCache
from app.core.runner import Runner
from app.core.snapshot import ClientSnapshot
from app.engine import Engine
from app.extensions.blocked import make as make_blocked
from app.rules import Context
from app.state import State
from app.unifi_client import UnifiClient

X = "a2:11:22:33:44:55"
HW = "00:11:22:33:44:55"
T0 = datetime(2026, 12, 9, 12, 0)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def cache(fetch, min_interval=900, clock=None, wall=lambda: T0):
    # first_delay=0: these tests are about the cache itself; the start-up
    # delay is covered in tests/test_background_reads.py.
    return RemoteBlockedCache(
        fetch, min_interval, clock=clock or Clock(), wall=wall, first_delay=0
    )


def run(c):
    c.refresh_if_due()
    c.join()


# --- UnifiClient.get_blocked_checked --------------------------------------


@patch("app.unifi_client.requests.post")
def test_get_blocked_checked_posts_stat_alluser(mock_post):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {
        "data": [
            {"_id": "u1", "mac": "AA:BB:CC:00:00:01", "blocked": True},
            {"_id": "u2", "mac": "aa:bb:cc:00:00:02", "blocked": False},
            {"_id": "u3", "mac": "aa:bb:cc:00:00:03"},
        ]
    }
    mock_post.return_value = resp
    c = UnifiClient("https://192.168.1.1:443/", "TOKEN", "default")
    rows, ok = c.get_blocked_checked()
    assert ok is True
    assert rows == [{"_id": "u1", "mac": "aa:bb:cc:00:00:01", "blocked": True}]
    url = mock_post.call_args.args[0]
    assert url == "https://192.168.1.1:443/proxy/network/api/s/default/stat/alluser"
    assert mock_post.call_args.kwargs["json"] == {"type": "blocked", "conn": "all"}
    assert mock_post.call_args.kwargs["timeout"] == 60


@patch("app.unifi_client.requests.post")
def test_get_blocked_checked_reports_failure(mock_post, capsys):
    mock_post.side_effect = RuntimeError("timeout")
    c = UnifiClient("https://192.168.1.1:443/", "TOKEN", "default")
    assert c.get_blocked_checked() == ([], False)
    assert "[ERROR]" in capsys.readouterr().out


# --- the cache --------------------------------------------------------------


def test_cache_respects_min_interval():
    calls, clock = [], Clock()
    c = cache(lambda: calls.append(1) or ([{"mac": X}], True), clock=clock)
    run(c)
    clock.t += 899
    run(c)
    assert len(calls) == 1
    clock.t += 2
    run(c)
    assert len(calls) == 2


def test_cache_get_returns_rows_and_as_of():
    c = cache(lambda: ([{"mac": "AA:BB:CC:00:00:01", "blocked": True}], True))
    assert c.get() == ([], None)
    run(c)
    assert c.get() == ([{"mac": "aa:bb:cc:00:00:01", "blocked": True}], T0)


def test_cache_drops_rows_not_flagged_blocked():
    c = cache(lambda: ([{"mac": X, "blocked": True}, {"mac": HW}], True))
    run(c)
    assert [r["mac"] for r in c.get()[0]] == [X]


def test_cache_failure_keeps_previous_rows(capsys):
    results = [([{"mac": X, "blocked": True}], True), ([], False)]
    clock, walls = Clock(), iter([T0, T0 + timedelta(minutes=20)])
    c = cache(lambda: results.pop(0), clock=clock, wall=lambda: next(walls))
    run(c)
    clock.t += 1000
    run(c)
    assert c.get() == ([{"mac": X, "blocked": True}], T0)


def test_cache_fetch_exception_keeps_previous_rows(capsys):
    def boom():
        raise RuntimeError("controller down")

    c = cache(boom)
    run(c)
    assert c.get() == ([], None)
    assert "[ERROR]" in capsys.readouterr().out


def test_cache_refresh_does_not_block_caller():
    started, release, calls = threading.Event(), threading.Event(), []

    def slow():
        calls.append(1)
        started.set()
        release.wait(5)
        return [{"mac": X, "blocked": True}], True

    clock = Clock()
    c = cache(slow, clock=clock)
    c.refresh_if_due()  # returns while the fetch is still waiting
    assert started.wait(5)
    assert c.get() == ([], None)
    clock.t += 10_000
    c.refresh_if_due()  # single-flight: no second fetch while one is out
    c.request_refresh()
    c.refresh_if_due()
    release.set()
    c.join()
    assert len(calls) == 1 and c.get()[1] == T0


def test_request_refresh_fetches_inside_min_interval():
    calls = []
    c = cache(lambda: calls.append(1) or ([], True))
    run(c)
    run(c)
    assert len(calls) == 1
    c.request_refresh()
    run(c)
    assert len(calls) == 2
    run(c)  # the request is used up
    assert len(calls) == 2


def test_request_during_fetch_triggers_one_more_fetch():
    """A block made while a fetch is out may be missed by it: fetch again."""
    started, release, calls = threading.Event(), threading.Event(), []

    def slow():
        calls.append(1)
        started.set()
        release.wait(5)
        return [], True

    c = cache(slow)
    c.refresh_if_due()
    assert started.wait(5)
    c.request_refresh()
    release.set()
    c.join()
    run(c)
    assert len(calls) == 2


def test_patch_updates_a_cached_row():
    c = cache(lambda: ([{"mac": X, "blocked": True, "name": "old"}], True))
    run(c)
    c.patch(X.upper(), name="new")
    assert c.get()[0][0]["name"] == "new"


# --- the runner -------------------------------------------------------------


def test_runner_fetches_blocked_list_at_most_once_per_interval(tmp_path):
    client = MagicMock()
    client.get_clients_checked.return_value = ([], True)
    client.get_blocked_checked.return_value = ([], True)
    remote = RemoteBlockedCache(
        client.get_blocked_checked, 900, clock=Clock(), first_delay=0
    )
    snap = ClientSnapshot(client.get_clients_checked)
    runner = Runner(snap, MagicMock(), threading.Lock(), 60, remote_blocked=remote)
    for _ in range(10):
        runner.step()
        remote.join()
    client.get_blocked_checked.assert_called_once_with()


def test_runner_without_cache_still_steps():
    snap = ClientSnapshot(lambda: ([], True))
    assert Runner(snap, MagicMock(), threading.Lock(), 60).step() == 60


def test_runner_survives_a_broken_cache(capsys):
    remote = MagicMock()
    remote.refresh_if_due.side_effect = RuntimeError("bad")
    snap = ClientSnapshot(lambda: ([{"mac": X}], True))
    runner = Runner(snap, MagicMock(), threading.Lock(), 60, remote_blocked=remote)
    assert runner.step() == 60 and snap.rows() == [{"mac": X}]
    assert "[ERROR]" in capsys.readouterr().out


# --- reconcile from the remote list ------------------------------------------


def _ctx(state, remote, now=T0, grace=timedelta(minutes=2), fetch_ok=True):
    return Context(
        now=now,
        state=state,
        fetch_ok=fetch_ok,
        release_grace=grace,
        remote_blocked=remote,
    )


def _released(actions):
    return [a.mac for a in actions if a.verb == "release"]


def test_annotated_mac_missing_from_remote_list_is_released(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=T0 - timedelta(hours=1))
    state.mark_blocked(HW, "manual", at=T0 - timedelta(hours=1))
    ext = make_blocked({"block_ttl_days": 0})
    actions = ext.tick([], _ctx(state, ([{"mac": HW, "blocked": True}], T0)))
    assert _released(actions) == [X]


def test_remote_release_waits_for_grace_before_the_fetch(tmp_path):
    """A block newer than the fetch (minus grace) may not be in that list yet."""
    state = State(str(tmp_path / "s.json"))
    as_of = T0 - timedelta(minutes=30)
    state.mark_blocked(X, "iphone-guard", at=as_of - timedelta(minutes=1))
    ext = make_blocked({"block_ttl_days": 0})
    assert _released(ext.tick([], _ctx(state, ([], as_of)))) == []


def test_no_successful_fetch_releases_nothing(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=T0 - timedelta(days=3))
    ext = make_blocked({"block_ttl_days": 0})
    assert _released(ext.tick([], _ctx(state, ([], None)))) == []
    assert _released(ext.tick([], _ctx(state, None))) == []


def test_already_released_mac_is_not_released_again(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=T0 - timedelta(hours=1))
    state.mark_released(X)
    ext = make_blocked({"block_ttl_days": 0})
    assert _released(ext.tick([], _ctx(state, ([], T0)))) == []


def test_engine_releases_from_a_failed_fetch_never(tmp_path):
    """A failed remote fetch keeps the last good list: nothing is inferred."""
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=datetime.now() - timedelta(hours=1))
    remote = RemoteBlockedCache(lambda: ([], False), 0, clock=Clock(), first_delay=0)
    run(remote)
    engine = Engine(
        MagicMock(),
        lambda: [make_blocked({"block_ttl_days": 0})],
        state,
        MagicMock(),
        config={},
        dry_run=False,
    )
    engine.remote_blocked = remote
    engine.tick([], True)
    assert state.is_blocked(X)


def test_engine_releases_from_a_successful_fetch(tmp_path):
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=datetime.now() - timedelta(hours=1))
    remote = RemoteBlockedCache(
        lambda: ([{"mac": HW, "blocked": True}], True), 0, clock=Clock(), first_delay=0
    )
    run(remote)
    engine = Engine(
        MagicMock(),
        lambda: [make_blocked({"block_ttl_days": 0})],
        state,
        MagicMock(),
        config={},
        dry_run=False,
    )
    engine.remote_blocked = remote
    log = engine.tick([], True)
    assert state.is_released(X)
    assert [e["verb"] for e in log] == ["released"]


def test_external_block_never_expires(tmp_path):
    """A MAC only UniFi lists as blocked (no annotation) is never expired."""
    state = State(str(tmp_path / "s.json"))
    remote = RemoteBlockedCache(
        lambda: ([{"mac": X, "blocked": True}], True), 0, clock=Clock(), first_delay=0
    )
    run(remote)
    client = MagicMock()
    engine = Engine(
        client,
        lambda: [make_blocked({"block_ttl_days": 1})],
        state,
        MagicMock(),
        config={},
        dry_run=False,
    )
    engine.remote_blocked = remote
    engine.tick([], True)
    client.unblock.assert_not_called()
    client.forget.assert_not_called()


# --- carry-forward fixes ------------------------------------------------------


def _host(tmp_path, block_ok=True):
    from app.core.host import Host

    client = MagicMock()
    client.block.return_value = block_ok
    client.unblock.return_value = True
    state = State(str(tmp_path / "s.json"))
    return Host(client=client, state=state, snapshot=MagicMock(), lock=threading.Lock())


def test_failed_manual_block_is_not_annotated(tmp_path):
    host = _host(tmp_path, block_ok=False)
    ext = make_blocked({"block_ttl_days": 7})
    assert ext.handle(host, "block", {"mac": X}) == {"ok": False}
    assert host.state.annotation(X) is None


def test_clear_released_logs_only_when_something_was_cleared(tmp_path):
    host = _host(tmp_path)
    ext = make_blocked({"block_ttl_days": 7})
    assert ext.handle(host, "clear_released", {"mac": X}) == {"ok": False}
    assert not [e for e in host.state.log if e["verb"] == "released_cleared"]
    host.state.mark_blocked(X, "iphone-guard")
    host.state.mark_released(X)
    assert ext.handle(host, "clear_released", {"mac": X}) == {"ok": True}
    assert [e["verb"] for e in host.state.log] == ["released_cleared"]


def test_manual_block_and_unblock_request_a_refresh(tmp_path):
    host = _host(tmp_path)
    host.remote_blocked = MagicMock()
    ext = make_blocked({"block_ttl_days": 7})
    ext.handle(host, "block", {"mac": X})
    ext.handle(host, "unblock", {"mac": X})
    assert host.remote_blocked.request_refresh.call_count == 2


def test_failed_manual_block_requests_no_refresh(tmp_path):
    host = _host(tmp_path, block_ok=False)
    host.remote_blocked = MagicMock()
    make_blocked({"block_ttl_days": 7}).handle(host, "block", {"mac": X})
    host.remote_blocked.request_refresh.assert_not_called()


def test_migration_blocked_at_keys_match_case_insensitively(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(
        json.dumps(
            {
                "extensions": {},
                "ui": {},
                "blocked": ["aa:bb"],
                "blocked_at": {"AA:BB": "2026-12-01T10:00:00"},
            }
        )
    )
    assert State(str(p)).annotation("aa:bb")["since"] == datetime(2026, 12, 1, 10, 0)


# --- fix round 1: never release on an empty or error response -----------------


def _post_returns(mock_post, body):
    resp = MagicMock(status_code=200)
    resp.json.return_value = body
    mock_post.return_value = resp
    return UnifiClient("https://192.168.1.1:443/", "TOKEN", "default")


@patch("app.unifi_client.requests.post")
def test_get_blocked_checked_body_without_data_is_a_failure(mock_post, capsys):
    c = _post_returns(mock_post, {"meta": {"rc": "ok"}})
    assert c.get_blocked_checked() == ([], False)
    assert "[ERROR]" in capsys.readouterr().out


@patch("app.unifi_client.requests.post")
def test_get_blocked_checked_rc_error_is_a_failure(mock_post, capsys):
    body = {"meta": {"rc": "error", "msg": "api.err.Invalid"}, "data": []}
    c = _post_returns(mock_post, body)
    assert c.get_blocked_checked() == ([], False)
    assert "[ERROR]" in capsys.readouterr().out


@patch("app.unifi_client.requests.post")
def test_get_blocked_checked_data_not_a_list_is_a_failure(mock_post, capsys):
    c = _post_returns(mock_post, {"meta": {"rc": "ok"}, "data": {"x": 1}})
    assert c.get_blocked_checked() == ([], False)
    capsys.readouterr()


@patch("app.unifi_client.requests.post")
def test_get_blocked_checked_rc_ok_with_rows(mock_post):
    body = {"meta": {"rc": "ok"}, "data": [{"mac": "AA:BB", "blocked": True}]}
    c = _post_returns(mock_post, body)
    assert c.get_blocked_checked() == ([{"mac": "aa:bb", "blocked": True}], True)


def test_empty_list_with_active_annotations_releases_nothing(tmp_path):
    """Real data had 18 rows: a sudden empty list is suspect, not a release."""
    state = State(str(tmp_path / "s.json"))
    state.mark_blocked(X, "iphone-guard", at=T0 - timedelta(hours=1))
    ext = make_blocked({"block_ttl_days": 0})
    assert _released(ext.tick([], _ctx(state, ([], T0)))) == []


def test_cache_garbage_result_counts_as_failure(capsys):
    results = [([{"mac": X, "blocked": True}], True), (None, True), ([1, "x"], True)]
    clock = Clock()
    c = cache(lambda: results.pop(0), min_interval=0, clock=clock)
    run(c)
    run(c)
    assert c.get() == ([{"mac": X, "blocked": True}], T0)
    assert "[ERROR]" in capsys.readouterr().out
    run(c)  # rows that are not dicts are dropped, the fetch itself is fine
    assert c.get() == ([], T0)


def test_failed_manual_unblock_keeps_the_annotation(tmp_path):
    host = _host(tmp_path)
    host.client.unblock.return_value = False
    host.remote_blocked = MagicMock()
    host.state.mark_blocked(X, "manual")
    ext = make_blocked({"block_ttl_days": 7})
    assert ext.handle(host, "unblock", {"mac": X}) == {"ok": False}
    assert host.state.is_blocked(X)
    host.remote_blocked.request_refresh.assert_not_called()

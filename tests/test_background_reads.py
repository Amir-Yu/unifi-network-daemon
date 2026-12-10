"""Background controller reads are staggered at start and pause while the
controller is failing, so the fragile UDR7 never sees a burst of reads."""

import threading
from datetime import datetime
from unittest.mock import MagicMock

from app.core.remote_blocked import RemoteBlockedCache
from app.core.runner import Runner
from app.core.snapshot import ClientSnapshot
from app.extensions.controller_health import ControllerHealthExtension
from app.extensions.controller_health.monitor import HealthMonitor
from tests.web_host import build_host

T0 = datetime(2026, 12, 9, 12)
UDM = {"type": "udm", "system-stats": {"cpu": "5", "mem": "40"}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _run(c):
    c.refresh_if_due()
    c.join()


# --- remote blocked cache: first fetch >= 10 s after start --------------------


def test_remote_first_fetch_waits_ten_seconds():
    calls, clock = [], Clock()
    c = RemoteBlockedCache(lambda: calls.append(1) or ([], True), 900, clock=clock)
    _run(c)
    clock.t += 9.9
    _run(c)
    assert calls == []
    clock.t += 0.1
    _run(c)
    assert len(calls) == 1
    clock.t += 899
    _run(c)  # then the normal interval applies
    assert len(calls) == 1


def test_remote_first_delay_is_a_parameter():
    calls, clock = [], Clock()
    c = RemoteBlockedCache(
        lambda: calls.append(1) or ([], True), 900, clock=clock, first_delay=30
    )
    clock.t += 29
    _run(c)
    assert calls == []
    clock.t += 1
    _run(c)
    assert len(calls) == 1


def test_request_refresh_is_not_held_back_by_first_delay():
    calls = []
    c = RemoteBlockedCache(lambda: calls.append(1) or ([], True), 900, clock=Clock())
    c.request_refresh()  # a manual block right after start
    _run(c)
    assert len(calls) == 1


# --- health monitor: first poll >= 60 s after start ---------------------------


def _monitor(clock, calls, **kw):
    return HealthMonitor(
        lambda: calls.append(1) or ([UDM], True),
        lambda: ([], True),
        clock=clock,
        wall=lambda: T0,
        **kw,
    )


def test_health_first_poll_waits_sixty_seconds():
    calls, clock = [], Clock()
    m = _monitor(clock, calls)
    m.poll_if_due(300)
    m.join()
    clock.t += 59
    m.poll_if_due(300)
    m.join()
    assert calls == []
    clock.t += 1
    m.poll_if_due(300)
    m.join()
    assert len(calls) == 1


def test_health_first_delay_is_a_parameter():
    calls, clock = [], Clock()
    m = _monitor(clock, calls, first_delay=0)
    m.poll_if_due(300)
    m.join()
    assert len(calls) == 1


# --- runner: order and back-off -----------------------------------------------


def test_runner_reads_stat_sta_before_kicking_the_remote_cache():
    order = []
    snap = ClientSnapshot(lambda: order.append("sta") or ([], True))
    remote = MagicMock()
    remote.refresh_if_due.side_effect = lambda: order.append("alluser")
    Runner(snap, MagicMock(), threading.Lock(), 60, remote_blocked=remote).step()
    assert order == ["sta", "alluser"]


def test_runner_skips_remote_refresh_while_stat_sta_keeps_failing():
    answers = [([], False)] * 3 + [([], True)]
    snap = ClientSnapshot(lambda: answers.pop(0))
    remote = MagicMock()
    runner = Runner(snap, MagicMock(), threading.Lock(), 60, remote_blocked=remote)
    runner.step()
    runner.step()
    assert remote.refresh_if_due.call_count == 2  # 1 and 2 failures: still tries
    runner.step()  # third failure in a row: back off
    assert remote.refresh_if_due.call_count == 2
    runner.step()  # recovered
    assert remote.refresh_if_due.call_count == 3


def test_snapshot_struggling_after_three_failures():
    answers = [([], False)] * 3 + [([], True)]
    snap = ClientSnapshot(lambda: answers.pop(0))
    seen = []
    for _ in range(4):
        snap.refresh()
        seen.append(snap.struggling())
    assert seen == [False, False, True, False]


# --- Controller Health: no extra reads while stat/sta fails --------------------


def test_health_poll_skipped_while_struggling_but_verdict_still_computed(tmp_path):
    monitor = MagicMock()
    monitor.latest.return_value = None
    ext = ControllerHealthExtension(monitor)
    host = build_host(tmp_path, extensions=[ext])
    answers = [([], False)] * 3 + [([], True)]
    host.snapshot = ClientSnapshot(lambda: answers.pop(0))
    for _ in range(3):
        host.snapshot.refresh()
    ext.on_step(host)
    monitor.poll_if_due.assert_not_called()
    assert ext.status_line(host) == "Unhealthy"
    host.snapshot.refresh()
    ext.on_step(host)
    monitor.poll_if_due.assert_called_once()

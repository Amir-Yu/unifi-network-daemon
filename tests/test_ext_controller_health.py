"""Controller Health: the monitor, the extension's verdict log/notify, its tab."""

import threading
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.snapshot import ClientSnapshot
from app.extensions.controller_health import ControllerHealthExtension, make
from app.extensions.controller_health.monitor import (
    HealthMonitor,
    gateway,
    parse_sample,
)
from app.web.app import create_app
from tests.web_host import auth, build_host

T0 = datetime(2026, 12, 9, 12)
UDM = {
    "type": "udm",
    "system-stats": {"cpu": "61.5", "mem": "88.1"},
    "sys_stats": {"loadavg_1": "27.19", "loadavg_5": "38.48", "loadavg_15": "34.62"},
    "uptime": 235194,
}
HEALTH = [
    {"subsystem": "wan", "status": "ok"},
    {"subsystem": "wlan", "status": "error"},
]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# --- monitor ----------------------------------------------------------------


def test_gateway_picks_udm_and_parses_fields():
    devs = [
        {"type": "usw"},
        {
            "type": "udm",
            "system-stats": {"cpu": "61.5", "mem": "88.1"},
            "sys_stats": {
                "loadavg_1": "27.19",
                "loadavg_5": "38.48",
                "loadavg_15": "34.62",
            },
            "uptime": 235194,
        },
    ]
    s = parse_sample(gateway(devs))
    assert (s["cpu_pct"], s["mem_pct"], s["load1"], s["uptime_s"]) == (
        61.5,
        88.1,
        27.19,
        235194,
    )
    assert (s["load5"], s["load15"]) == (38.48, 34.62)


def test_gateway_types_and_absence():
    assert gateway([{"type": "uxg", "n": 1}]) == {"type": "uxg", "n": 1}
    assert gateway([{"type": "ugw"}]) == {"type": "ugw"}
    assert gateway([{"type": "uap"}, "junk", None]) is None
    assert gateway([]) is None


def test_missing_or_bad_fields_are_none():
    s = parse_sample({"type": "udm", "system-stats": {"cpu": "n/a"}})
    assert s == {
        "cpu_pct": None,
        "mem_pct": None,
        "load1": None,
        "load5": None,
        "load15": None,
        "uptime_s": None,
    }
    junk = parse_sample({"system-stats": "x", "sys_stats": [], "uptime": "soon"})
    assert set(junk.values()) == {None}


def monitor(devices=([UDM], True), health=(HEALTH, True), retain=288, clock=None):
    return HealthMonitor(
        lambda: devices,
        lambda: health,
        clock=clock or Clock(),
        wall=lambda: T0,
        retain=retain,
        first_delay=0,  # the start-up delay: tests/test_background_reads.py
    )


def test_poll_stores_sample_and_subsystems():
    m = monitor()
    m.poll_if_due(300)
    m.join()
    assert m.samples() == [{"at": T0, **parse_sample(UDM)}]
    assert m.subsystems() == HEALTH


def test_failed_or_gatewayless_poll_adds_nothing(capsys):
    m = monitor(devices=([], False), health=([], False))
    m.poll_if_due(300)
    m.join()
    m2 = monitor(devices=([{"type": "usw"}], True))
    m2.poll_if_due(300)
    m2.join()
    assert m.samples() == [] and m.subsystems() == [] and m2.samples() == []


def test_poll_respects_interval_and_single_flight():
    clock, calls = Clock(), []
    m = HealthMonitor(
        lambda: calls.append(1) or ([UDM], True),
        lambda: (HEALTH, True),
        clock=clock,
        wall=lambda: T0,
        first_delay=0,
    )
    m.poll_if_due(300)
    m.join()
    clock.t += 299
    m.poll_if_due(300)  # within the interval of the last poll
    m.join()
    assert len(calls) == 1
    clock.t += 1
    m.poll_if_due(300)
    m.join()
    assert len(calls) == 2


def test_poll_in_flight_returns_at_once():
    clock, calls = Clock(), []
    started, release = threading.Event(), threading.Event()

    def slow():
        calls.append(1)
        started.set()
        assert release.wait(5)
        return [UDM], True

    m = HealthMonitor(
        slow, lambda: (HEALTH, True), clock=clock, wall=lambda: T0, first_delay=0
    )
    m.poll_if_due(300)
    assert started.wait(5)
    clock.t += 10_000  # long due, but the first poll is still out
    m.poll_if_due(300)  # returns at once: we got here while slow() blocks
    assert len(calls) == 1
    release.set()
    m.join()
    assert len(calls) == 1 and len(m.samples()) == 1


def test_fetch_exception_is_swallowed(capsys):
    def boom():
        raise RuntimeError("stalled")

    m = HealthMonitor(boom, boom, clock=Clock(), wall=lambda: T0, first_delay=0)
    m.poll_if_due(300)
    m.join()
    assert m.samples() == [] and "stalled" in capsys.readouterr().out


def test_history_capped_at_retain():
    clock = Clock()
    m = monitor(retain=3, clock=clock)
    for _ in range(5):
        m.poll_if_due(300)
        m.join()
        clock.t += 300
    assert len(m.samples()) == 3


# --- extension ----------------------------------------------------------------


def test_identity_and_settings():
    ext = make({"client": MagicMock()})
    assert (ext.id, ext.name, ext.order, ext.core) == (
        "controller-health",
        "Controller Health",
        60,
        False,
    )
    assert [(f.key, f.type, f.default, f.min) for f in ext.settings] == [
        ("poll_minutes", "number", 5, 2),
        ("notify_on_unhealthy", "bool", False, None),
    ]
    assert ext.tab_template == "controller-health/tab.html"


def test_make_without_a_client_never_fetches():
    ext = make({})
    ext.monitor.poll_if_due(0)
    ext.monitor.join()
    assert ext.monitor.samples() == []


def _ext(notifier=None, **kw):
    ext = ControllerHealthExtension(monitor(**kw), notifier)
    ext.template_dir = (
        Path(__file__).parent.parent
        / "app"
        / "extensions"
        / "controller_health"
        / "templates"
    )
    return ext


def _host(tmp_path, ext, answers):
    host = build_host(tmp_path, extensions=[ext])
    walls = iter(T0 + timedelta(minutes=i) for i in range(1000))
    host.snapshot = ClientSnapshot(lambda: answers.pop(0), wall=lambda: next(walls))
    return host


def _step(host, ext, refreshes=1):
    for _ in range(refreshes):
        host.snapshot.refresh()
    ext.on_step(host)
    ext.monitor.join()


def test_poll_minutes_clamped_and_used(tmp_path):
    m = MagicMock()
    m.latest.return_value = None
    ext = ControllerHealthExtension(m)
    host = build_host(tmp_path, extensions=[ext])
    ext.on_step(host)
    host.state.set_ext_setting("controller-health", "poll_minutes", 1)
    ext.on_step(host)
    assert [c.args for c in m.poll_if_due.call_args_list] == [(300,), (120,)]


def test_verdict_change_logged_once_and_notifies_when_enabled(tmp_path):
    notifier = MagicMock()
    calm = dict(UDM, **{"sys_stats": {"loadavg_1": "1"}, "system-stats": {"mem": "40"}})
    ext = _ext(notifier, devices=([calm], True))
    answers = [([], True)] + [([], False)] * 3 + [([], True)] * 20
    host = _host(tmp_path, ext, answers)
    host.state.set_ext_setting("controller-health", "notify_on_unhealthy", True)
    log = lambda: [e for e in host.state.log if e.get("verb") == "health_changed"]

    _step(host, ext)  # first verdict after start: Unknown -> Healthy, not logged
    assert ext.status_line(host) == "Healthy" and log() == []
    _step(host, ext, refreshes=3)  # three failures in a row
    _step(host, ext, refreshes=0)  # same verdict again: no second entry
    assert ext.status_line(host) == "Unhealthy"
    assert [(e["ext"], e["message"]) for e in log()] == [
        ("controller-health", "Unhealthy: last 3 fetches failed")
    ]
    _step(host, ext)  # recovers to Strained (a failure in the last 10)
    assert [e["message"] for e in log()][
        -1
    ] == "Strained: 3 of the last 10 fetches failed"
    texts = [c.args[0] for c in notifier.send.call_args_list]
    assert texts == [
        "Controller health: Unhealthy: last 3 fetches failed",
        "Controller health recovered: Strained: 3 of the last 10 fetches failed",
    ]
    assert host.state.log[-1]["ts"]  # a normal log entry: has a timestamp


def test_no_notify_unless_enabled(tmp_path):
    notifier = MagicMock()
    ext = _ext(notifier)
    host = _host(tmp_path, ext, [([], True)] + [([], False)] * 3)
    _step(host, ext)
    _step(host, ext, refreshes=3)
    assert ext.status_line(host) == "Unhealthy"
    notifier.send.assert_not_called()


def _health_log(host):
    return [e["message"] for e in host.state.log if e.get("verb") == "health_changed"]


def test_restart_into_unhealthy_after_failed_fetches_logs_and_notifies(tmp_path):
    notifier = MagicMock()
    ext = _ext(notifier, devices=([], True))  # no gateway: fetches decide
    host = _host(tmp_path, ext, [([], False)] * 3)
    host.state.set_ext_setting("controller-health", "notify_on_unhealthy", True)
    _step(host, ext, refreshes=3)  # the very first step after start
    _step(host, ext, refreshes=0)  # unchanged: nothing more
    assert _health_log(host) == ["Unhealthy: last 3 fetches failed"]
    notifier.send.assert_called_once_with(
        "Controller health: Unhealthy: last 3 fetches failed"
    )


def test_restart_into_unhealthy_from_memory_logs_and_notifies(tmp_path):
    notifier = MagicMock()
    full = dict(UDM, **{"sys_stats": {"loadavg_1": "1"}, "system-stats": {"mem": "96"}})
    ext = _ext(notifier, devices=([full], True))
    ext.monitor.poll_if_due(0)  # a sample is in before the first step
    ext.monitor.join()
    host = _host(tmp_path, ext, [([], True)])
    host.state.set_ext_setting("controller-health", "notify_on_unhealthy", True)
    _step(host, ext)
    assert _health_log(host) == ["Unhealthy: memory 96% ≥ 95%"]
    notifier.send.assert_called_once_with(
        "Controller health: Unhealthy: memory 96% ≥ 95%"
    )


def test_restart_into_strained_stays_silent(tmp_path):
    notifier = MagicMock()
    ext = _ext(notifier, devices=([], True))
    host = _host(tmp_path, ext, [([], True), ([], False)])
    host.state.set_ext_setting("controller-health", "notify_on_unhealthy", True)
    _step(host, ext, refreshes=2)
    assert ext.status_line(host) == "Strained"
    assert _health_log(host) == [] and notifier.send.call_count == 0


def test_notifier_failure_is_swallowed(tmp_path, capsys):
    notifier = MagicMock()
    notifier.send.side_effect = RuntimeError("webhook down")
    ext = _ext(notifier, devices=([], True))
    host = _host(tmp_path, ext, [([], False)] * 3)
    host.state.set_ext_setting("controller-health", "notify_on_unhealthy", True)
    _step(host, ext, refreshes=3)  # must not raise
    notifier.send.assert_called_once()
    assert _health_log(host) == ["Unhealthy: last 3 fetches failed"]  # still logged
    assert "webhook down" in capsys.readouterr().out


def test_disabled_extension_never_polls(tmp_path, monkeypatch):
    from app.main import build_host as real_build_host
    from app.unifi_client import UnifiClient

    devices = MagicMock(return_value=([UDM], True))
    monkeypatch.setattr(UnifiClient, "get_devices_checked", lambda self: devices())
    monkeypatch.setattr(UnifiClient, "get_health_checked", lambda self: (HEALTH, True))
    monkeypatch.setattr(UnifiClient, "get_clients_checked", lambda self: ([], True))
    monkeypatch.setattr(UnifiClient, "get_blocked_checked", lambda self: ([], True))
    env = {
        "UNIFI_TOKEN": "t",
        "STATE_PATH": str(tmp_path / "s.json"),
        "RULES_PATH": str(tmp_path / "none.yml"),
    }
    host = real_build_host(env)
    ext = host.registry.get("controller-health")
    host.state.set_ext_enabled("controller-health", False)
    host.runner.step()
    host.remote_blocked.join(5)
    ext.monitor.join()
    devices.assert_not_called()
    host.state.set_ext_enabled("controller-health", True)
    real = ext.monitor._clock
    later = [0.0]
    ext.monitor._clock = lambda: real() + later[0]
    host.runner.step()  # enabled, but the first poll waits 60 s after start
    ext.monitor.join()
    devices.assert_not_called()
    later[0] = 60
    host.runner.step()  # rules still paused: the poll runs anyway
    ext.monitor.join()
    devices.assert_called_once()


# --- tab ----------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    ext = _ext()
    host = _host(tmp_path, ext, [([], True)] * 50)
    c = TestClient(create_app(host, autostart=False))
    c.headers.update(auth())
    c.host, c.ext = host, ext
    return c


def test_tab_renders_without_data(client):
    r = client.get("/x/controller-health/tab")
    assert r.status_code == 200
    assert 'class="verdict verdict-unknown"' in r.text and ">Unknown<" in r.text
    assert "<polyline" not in r.text and "—" in r.text
    assert "Poll every (minutes)" in r.text  # settings form


def test_tab_renders_cards_and_sparklines(client):
    host, ext = client.host, client.ext
    _step(host, ext, refreshes=2)
    clock = ext.monitor._clock
    clock.t += 300
    _step(host, ext)
    body = client.get("/x/controller-health/tab").text
    assert ">Unhealthy<" in body and "load 27.19 ≥ 16" in body
    for text in ("61.5%", "88.1%", "27.19", "38.48", "34.62", "2d 17h"):
        assert text in body
    assert body.count("<polyline") == 3
    assert "wan" in body and "error" in body
    assert "0 of last 3" in body  # three fetches so far
    assert client.host.client.method_calls == []  # the tab never reads UniFi

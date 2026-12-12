"""Uptime Kuma: metrics parsing, the background monitor, the tab."""

from unittest.mock import MagicMock

import pytest
import requests
from fastapi.testclient import TestClient

from app.extensions.uptime_kuma import UptimeKumaExtension, KumaMonitor, make
from app.extensions.uptime_kuma.metrics import make_fetch, parse_metrics
from app.web.app import create_app
from tests.web_host import auth, build_host, real_extensions
from pathlib import Path

METRICS = '''# HELP monitor_status Monitor Status
monitor_status{monitor_name="Router",monitor_type="ping",monitor_url="null",monitor_hostname="192.168.0.1",monitor_port="null"} 1
monitor_status{monitor_name="NAS \\"main\\"",monitor_type="port",monitor_url="null",monitor_hostname="nas",monitor_port="445"} 0
monitor_status{monitor_name="Blog",monitor_type="http",monitor_url="https://blog.example",monitor_hostname="null",monitor_port="null"} 2
monitor_response_time{monitor_name="Router",monitor_type="ping",monitor_url="null",monitor_hostname="192.168.0.1",monitor_port="null"} 3
monitor_response_time{monitor_name="Blog",monitor_type="http",monitor_url="https://blog.example",monitor_hostname="null",monitor_port="null"} -1
monitor_cert_days_remaining{monitor_name="Blog",monitor_type="http",monitor_url="https://blog.example",monitor_hostname="null",monitor_port="null"} 42
'''


def test_parse_metrics():
    by = {m["name"]: m for m in parse_metrics(METRICS)}
    assert by["Router"] | {} == {"name": "Router", "type": "ping", "status": "up",
                                  "response_ms": 3.0, "cert_days": None, "target": "192.168.0.1"}
    assert by['NAS "main"']["status"] == "down" and by['NAS "main"']["target"] == "nas:445"
    assert by["Blog"]["status"] == "pending" and by["Blog"]["response_ms"] is None
    assert by["Blog"]["cert_days"] == 42 and by["Blog"]["target"] == "https://blog.example"


def _resp(status=200, body=METRICS):
    r = MagicMock(status_code=status)
    r.iter_content.return_value = [body.encode()]
    r.__enter__.return_value = r
    return r


def test_fetch_uses_key_as_basic_password(monkeypatch):
    get = MagicMock(return_value=_resp())
    monkeypatch.setattr(requests, "get", get)
    monitors, err = make_fetch("http://kuma:3001/", "KEY")()
    assert err == "" and len(monitors) == 3
    assert get.call_args.args[0] == "http://kuma:3001/metrics"
    assert get.call_args.kwargs["auth"] == ("", "KEY")
    assert get.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("resp,msg", [(_resp(401), "rejected"), (_resp(500), "HTTP 500")])
def test_fetch_errors(monkeypatch, resp, msg):
    monkeypatch.setattr(requests, "get", MagicMock(return_value=resp))
    monitors, err = make_fetch("http://k", "K")()
    assert monitors == [] and msg in err


def test_fetch_unreachable_hides_url_and_key(monkeypatch):
    monkeypatch.setattr(requests, "get", MagicMock(side_effect=requests.ConnectionError("boom http://k KEY")))
    _, err = make_fetch("http://k", "KEY")()
    assert "KEY" not in err and "http://k" not in err


def test_make_unconfigured_and_configured():
    assert make({"env": {}}).monitor.configured is False
    assert make({"env": {"UPTIME_KUMA_URL": "kuma:3001", "UPTIME_KUMA_API_KEY": "k"}}).monitor.configured is False
    ext = make({"env": {"UPTIME_KUMA_URL": "http://kuma:3001", "UPTIME_KUMA_API_KEY": "k"}})
    assert ext.monitor.configured is True


def test_monitor_single_flight_and_interval():
    class Clock:
        t = 0.0
        def __call__(self): return self.t
    clock, calls = Clock(), []
    def fetch():
        calls.append(1)
        return [{"name": "a", "status": "up"}], ""
    mon = KumaMonitor(fetch, clock=clock)
    mon.poll_if_due(60); mon.join()
    mon.poll_if_due(60); mon.join()
    assert len(calls) == 1
    clock.t += 61
    mon.poll_if_due(60); mon.join()
    assert len(calls) == 2 and mon.snapshot()[0][0]["name"] == "a"


def test_monitor_keeps_last_good_on_error():
    results = iter([([{"name": "a", "status": "up"}], ""), ([], "down")])
    t = [0.0]
    mon = KumaMonitor(lambda: next(results), clock=lambda: t[0])
    mon.poll_if_due(1); mon.join(); t[0] = 100; mon.poll_if_due(1); mon.join()
    monitors, err, at = mon.snapshot()
    assert monitors and err == "down" and at is not None


def _client(tmp_path, monitor, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    ext = UptimeKumaExtension(monitor, "http://kuma:3001")
    ext.template_dir = Path(__import__("app.extensions").extensions.__file__).parent / "uptime_kuma" / "templates"
    host = build_host(tmp_path, extensions=real_extensions() + [ext])
    c = TestClient(create_app(host, autostart=False), headers=auth())
    return c, ext, host


def test_tab_not_configured(tmp_path, monkeypatch):
    c, *_ = _client(tmp_path, KumaMonitor(None), monkeypatch)
    body = c.get("/x/uptime-kuma/tab").text
    assert "UPTIME_KUMA_API_KEY" in body and "<table" not in body


def test_tab_lists_down_first(tmp_path, monkeypatch):
    mon = KumaMonitor(lambda: (parse_metrics(METRICS), ""))
    c, ext, host = _client(tmp_path, mon, monkeypatch)
    ext.on_step(host); mon.join()
    body = c.get("/x/uptime-kuma/tab").text
    assert "1 down" in body
    assert body.index("NAS") < body.index("Blog") < body.index("Router")
    assert ext.status_line(host) == "1 down"


def test_tab_shows_error_banner(tmp_path, monkeypatch):
    mon = KumaMonitor(lambda: ([], "Uptime Kuma rejected the API key"))
    c, ext, host = _client(tmp_path, mon, monkeypatch)
    ext.on_step(host); mon.join()
    assert "rejected the API key" in c.get("/x/uptime-kuma/tab").text
    assert ext.status_line(host) == "Unreachable"

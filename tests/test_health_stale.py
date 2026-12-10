"""Controller Health ignores a gateway sample older than 3 poll intervals: the
verdict does not use it, and the tab marks it stale instead of current."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.snapshot import ClientSnapshot
from app.web.app import create_app
from tests.test_ext_controller_health import UDM, Clock, _ext
from tests.web_host import auth, build_host

T0 = datetime(2026, 12, 9, 12)
FULL = dict(UDM, **{"sys_stats": {"loadavg_1": "1"}, "system-stats": {"mem": "96"}})


class Wall:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("UI_PASSWORD", "secret")
    ext = _ext(devices=([FULL], True))
    wall = Wall()
    ext.monitor._wall = wall
    ext.monitor.poll_if_due(0)  # one sample at T0: memory 96%
    ext.monitor.join()
    host = build_host(tmp_path, extensions=[ext])
    host.snapshot = ClientSnapshot(lambda: ([], True), wall=wall)
    client = TestClient(create_app(host, autostart=False))
    client.headers.update(auth())
    return host, ext, wall, client


def _step(host, ext):
    host.snapshot.refresh()
    ext.on_step(host)
    ext.monitor.join()


def test_fresh_sample_still_drives_the_verdict(setup):
    host, ext, wall, client = setup
    wall.now = T0 + timedelta(minutes=15)  # exactly 3 x 5 min: still usable
    ext.monitor._clock = Clock()  # no new poll is due on this clock
    _step(host, ext)
    assert ext.status_line(host) == "Unhealthy"
    assert "(stale)" not in client.get("/x/controller-health/tab").text


def test_stale_sample_is_ignored_by_the_verdict(setup):
    host, ext, wall, client = setup
    ext.monitor._clock = Clock()  # no new poll: the sample just ages
    wall.now = T0 + timedelta(minutes=15, seconds=1)
    _step(host, ext)
    assert ext.status_line(host) == "Healthy"  # memory 96% no longer counts


def test_stale_window_follows_poll_minutes(setup):
    host, ext, wall, client = setup
    ext.monitor._clock = Clock()
    host.state.set_ext_setting("controller-health", "poll_minutes", 10)
    wall.now = T0 + timedelta(minutes=29)  # 3 x 10 min
    _step(host, ext)
    assert ext.status_line(host) == "Unhealthy"


def test_tab_marks_a_stale_sample(setup):
    host, ext, wall, client = setup
    ext.monitor._clock = Clock()
    wall.now = T0 + timedelta(hours=1)
    _step(host, ext)
    body = client.get("/x/controller-health/tab").text
    assert "sample from 12:00 (stale)" in body

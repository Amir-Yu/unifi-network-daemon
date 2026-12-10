"""Polls the controller's own health, lightly, in the background.

Every `poll_if_due()` (kicked by the runner via the extension's on_step)
starts at most one `stat/device` + `stat/health` read on a daemon thread, and
only once per interval, and never before `first_delay` seconds after start
(the start-up reads go first): the loop never waits on it. History stays in memory
(`retain` samples, 288 = 24 h at 5 min); it is lost on restart. Same
single-flight pattern as app/core/remote_blocked.py.
"""

import threading
import time
from collections import deque
from datetime import datetime
from typing import Callable

GATEWAY_TYPES = ("udm", "ugw", "uxg")

Fetch = Callable[[], tuple[list, bool]]


def gateway(devices) -> dict | None:
    """The gateway's entry in `stat/device` (a UDR7 reports `udm`), or None."""
    for d in devices or []:
        if isinstance(d, dict) and d.get("type") in GATEWAY_TYPES:
            return d
    return None


def _num(value, kind=float):
    try:
        return kind(value)
    except (TypeError, ValueError):
        return None


def _section(dev: dict, key: str) -> dict:
    value = dev.get(key)
    return value if isinstance(value, dict) else {}


def parse_sample(dev: dict | None) -> dict:
    """CPU %, memory %, load 1/5/15 and uptime; None for anything missing."""
    dev = dev if isinstance(dev, dict) else {}
    stats, sys = _section(dev, "system-stats"), _section(dev, "sys_stats")
    return {
        "cpu_pct": _num(stats.get("cpu")),
        "mem_pct": _num(stats.get("mem")),
        "load1": _num(sys.get("loadavg_1")),
        "load5": _num(sys.get("loadavg_5")),
        "load15": _num(sys.get("loadavg_15")),
        "uptime_s": _num(dev.get("uptime"), int),
    }


class HealthMonitor:
    def __init__(
        self,
        fetch_devices: Fetch,
        fetch_health: Fetch,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = datetime.now,
        retain: int = 288,
        first_delay: float = 60,
    ):
        self._fetch_devices = fetch_devices
        self._fetch_health = fetch_health
        self._clock = clock
        self._wall = wall
        self._lock = threading.Lock()  # guards every field below
        self._samples: deque[dict] = deque(maxlen=retain)
        self._subsystems: list[dict] = []
        self._last_try: float | None = None
        self._not_before = clock() + first_delay
        self._thread: threading.Thread | None = None

    def poll_if_due(self, min_interval_s: float) -> None:
        """Start a poll in the background unless one is out or was recent."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if self._clock() < self._not_before:
                return
            if (
                self._last_try is not None
                and self._clock() - self._last_try < min_interval_s
            ):
                return
            self._last_try = self._clock()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        """Wait for a poll in flight, if any (tests and shutdown)."""
        with self._lock:
            t = self._thread
        if t is not None:
            t.join(timeout)

    def _run(self) -> None:
        try:
            devices, ok = self._fetch_devices()
            gw = gateway(devices) if ok else None
            if gw is not None:
                sample = {"at": self._wall(), **parse_sample(gw)}
                with self._lock:
                    self._samples.append(sample)
            rows, ok = self._fetch_health()
            if ok:
                subs = [
                    {
                        "subsystem": str(r.get("subsystem", "")),
                        "status": str(r.get("status", "")),
                    }
                    for r in rows
                    if isinstance(r, dict)
                ]
                with self._lock:
                    self._subsystems = subs
        except Exception as e:
            print(f"[ERROR] controller health poll failed: {e}")

    def now(self) -> datetime:
        """The wall clock samples are stamped with (for their age)."""
        return self._wall()

    def samples(self) -> list[dict]:
        with self._lock:
            return [dict(s) for s in self._samples]

    def latest(self) -> dict | None:
        with self._lock:
            return dict(self._samples[-1]) if self._samples else None

    def subsystems(self) -> list[dict]:
        with self._lock:
            return [dict(s) for s in self._subsystems]

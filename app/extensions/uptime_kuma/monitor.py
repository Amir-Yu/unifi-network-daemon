"""Polls Uptime Kuma in the background; the tab reads the last result.

Same single-flight pattern as controller_health/monitor.py: at most one fetch
on a daemon thread, no more often than the interval, never waited on.
"""

import threading
import time
from datetime import datetime
from typing import Callable

Fetch = Callable[[], tuple[list, str]]


class KumaMonitor:
    def __init__(self, fetch: Fetch | None, clock=time.monotonic, wall=datetime.now):
        self._fetch = fetch  # None: not configured
        self._clock = clock
        self._wall = wall
        self._lock = threading.Lock()
        self._monitors: list[dict] = []
        self._error = ""
        self._at: datetime | None = None  # last successful poll
        self._last_try: float | None = None
        self._thread: threading.Thread | None = None

    @property
    def configured(self) -> bool:
        return self._fetch is not None

    def poll_if_due(self, min_interval_s: float) -> None:
        if self._fetch is None:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if self._last_try is not None and self._clock() - self._last_try < min_interval_s:
                return
            self._last_try = self._clock()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        with self._lock:
            t = self._thread
        if t is not None:
            t.join(timeout)

    def _run(self) -> None:
        try:
            monitors, error = self._fetch()
        except Exception as e:
            monitors, error = [], f"poll failed ({type(e).__name__})"
        with self._lock:
            self._error = error
            if not error:
                self._monitors, self._at = monitors, self._wall()

    def snapshot(self) -> tuple[list[dict], str, datetime | None]:
        with self._lock:
            return [dict(m) for m in self._monitors], self._error, self._at

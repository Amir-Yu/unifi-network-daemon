"""In-memory snapshot of the controller's client list.

The runner loop refreshes it; the web layer only reads it, so the UI never
talks to the UniFi controller directly.
"""

import threading
import time
from collections import deque
from datetime import datetime
from typing import Callable

TIMINGS_KEPT = 120
# After this many failed fetches in a row the other background reads
# (blocked list, Controller Health) pause until stat/sta recovers.
STRUGGLING_FAILURES = 3


class ClientSnapshot:
    def __init__(
        self,
        fetch: Callable[[], tuple[list[dict], bool]],
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = datetime.now,
        max_backoff: float = 300,
        timer: Callable[[], float] = time.monotonic,  # times each fetch
    ):
        self._fetch = fetch
        self._clock = clock
        self._wall = wall
        self._timer = timer
        self._max_backoff = max_backoff
        self._flight = threading.Lock()  # single-flight guard for refresh()
        self._lock = threading.Lock()  # guards the fields below
        self._rows: list[dict] = []
        self._fetched_at: datetime | None = None
        self._fetched_mono: float | None = None
        self._ok = False
        self._failures = 0
        self._duration: float | None = None
        # (when, seconds, ok) per fetch, for Controller Health. Memory only.
        self._timings: deque[tuple[datetime, float, bool]] = deque(maxlen=TIMINGS_KEPT)

    def refresh(self) -> bool:
        if not self._flight.acquire(blocking=False):
            return False
        try:
            start = self._timer()
            try:
                rows, ok = self._fetch()
            except Exception as e:
                print(f"[ERROR] client snapshot fetch failed: {e}")
                rows, ok = [], False
            took = self._timer() - start
            when = self._wall()
            with self._lock:
                self._duration = took
                self._timings.append((when, took, bool(ok)))
                if ok:
                    self._rows = [dict(r) for r in rows]
                    self._fetched_at = when
                    self._fetched_mono = self._clock()
                    self._failures = 0
                else:
                    self._failures += 1
                self._ok = ok
            return ok
        finally:
            self._flight.release()

    def rows(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._rows]

    def status(self) -> dict:
        with self._lock:
            age = (
                None
                if self._fetched_mono is None
                else self._clock() - self._fetched_mono
            )
            return {
                "fetched_at": self._fetched_at,
                "ok": self._ok,
                "failures": self._failures,
                "age_s": age,
                "duration_s": self._duration,
            }

    def struggling(self) -> bool:
        """True while the last STRUGGLING_FAILURES fetches all failed."""
        with self._lock:
            return self._failures >= STRUGGLING_FAILURES

    def timings(self) -> list[tuple[datetime, float, bool]]:
        """(when, seconds, ok) of the last TIMINGS_KEPT fetches, oldest first."""
        with self._lock:
            return list(self._timings)

    def next_delay(self, interval: float) -> float:
        with self._lock:
            failures = self._failures
        if failures == 0:
            return interval
        return min(interval * 2 ** min(failures, 16), self._max_backoff)

    def patch(self, mac: str, **fields) -> None:
        mac = mac.lower()
        with self._lock:
            for row in self._rows:
                if str(row.get("mac", "")).lower() == mac:
                    row.update(fields)

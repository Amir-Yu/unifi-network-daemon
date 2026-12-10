"""A cached copy of UniFi's own blocked-client list.

Blocked devices are usually offline, so `stat/sta` does not show them. The
runner kicks `refresh_if_due()` every step; the fetch runs on a daemon thread
so the loop never waits on it, at most one at a time, and at most once per
`min_interval` unless `request_refresh()` asked for one sooner (after a
manual block or unblock). The first fetch waits `first_delay` seconds after
start, so it never lands on top of the first stat/sta. A failed fetch keeps the last good list and its
"as of" time. The web layer only reads `get()`.
"""

import threading
import time
from datetime import datetime
from typing import Callable


class RemoteBlockedCache:
    def __init__(
        self,
        fetch: Callable[[], tuple[list[dict], bool]],
        min_interval: float = 900,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = datetime.now,
        first_delay: float = 10,
    ):
        self._fetch = fetch
        self.min_interval = min_interval
        self._clock = clock
        self._wall = wall
        self._lock = threading.Lock()  # guards every field below
        self._rows: list[dict] = []
        self._as_of: datetime | None = None
        # As if the last try was min_interval - first_delay ago.
        self._last_try = clock() - min_interval + first_delay
        self._due = False
        self._thread: threading.Thread | None = None

    def refresh_if_due(self) -> None:
        """Start a fetch in the background if one is due and none is out."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            fresh = self._clock() - self._last_try < self.min_interval
            if fresh and not self._due:
                return
            self._last_try = self._clock()
            self._due = False
            started = self._wall()
            self._thread = threading.Thread(
                target=self._run, args=(started,), daemon=True
            )
            self._thread.start()

    def request_refresh(self) -> None:
        """Make the next refresh_if_due() fetch, even inside min_interval."""
        with self._lock:
            self._due = True

    def join(self, timeout: float | None = None) -> None:
        """Wait for a fetch in flight, if any (tests and shutdown)."""
        with self._lock:
            t = self._thread
        if t is not None:
            t.join(timeout)

    def _run(self, started: datetime) -> None:
        try:
            rows, ok = self._fetch()
            if not ok:
                return  # keep the last good list and its time
            clean = [
                {**r, "mac": str(r.get("mac") or "").strip().lower()}
                for r in rows
                if isinstance(r, dict) and r.get("blocked") and r.get("mac")
            ]
        except Exception as e:  # garbage such as (None, True) is a failure too
            print(f"[ERROR] blocked list fetch failed: {e}")
            return
        with self._lock:
            self._rows = clean
            # The list reflects UniFi when the request went out.
            self._as_of = started

    def get(self) -> tuple[list[dict], datetime | None]:
        """(rows, as of) from the last good fetch; ([], None) before one."""
        with self._lock:
            return [dict(r) for r in self._rows], self._as_of

    def patch(self, mac: str, **fields) -> None:
        mac = mac.lower()
        with self._lock:
            for row in self._rows:
                if row["mac"] == mac:
                    row.update(fields)

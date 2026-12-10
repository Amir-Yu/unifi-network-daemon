"""Background loop: the only place that reads clients from the controller.

Every cycle refreshes the ClientSnapshot; when rules are active it also hands
the snapshot rows to the engine. Stop/Start toggle the rules, never the fetch.
After the stat/sta fetch it kicks the remote blocked-list cache, which
fetches in the background only when due (skipped while stat/sta keeps
failing), and then calls `on_step` (each enabled extension's hook).
"""

import threading
from typing import Callable

from app.core.snapshot import ClientSnapshot


class Runner:
    def __init__(
        self,
        snapshot: ClientSnapshot,
        tick: Callable[[list[dict], bool], object],
        lock: threading.Lock,
        interval: float,
        remote_blocked=None,
        on_step: Callable[[], None] | None = None,
    ):
        self.snapshot = snapshot
        self.interval = interval
        self._tick = tick
        self.remote_blocked = remote_blocked
        self._on_step = on_step
        self._lock = lock
        self._ctl = threading.Lock()
        self._rules_active = False
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def step(self) -> float:
        ok = self.snapshot.refresh()
        # Kicked after stat/sta, never alongside it, and paused while stat/sta
        # keeps failing: the controller gets no extra reads when it struggles.
        if self.remote_blocked is not None and not self.snapshot.struggling():
            try:
                self.remote_blocked.refresh_if_due()
            except Exception as e:
                print(f"[ERROR] blocked list refresh failed: {e}")
        if self._rules_active:
            try:
                with self._lock:
                    self._tick(self.snapshot.rows(), ok)
            except Exception as e:
                print(f"[ERROR] tick failed: {e}")
        if self._on_step is not None:  # extensions' per-step hooks
            try:
                self._on_step()
            except Exception as e:
                print(f"[ERROR] on_step failed: {e}")
        return self.snapshot.next_delay(self.interval)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                delay = self.step()
            except Exception as e:
                print(f"[ERROR] runner step failed: {e}")
                delay = self.interval
            self._stop.wait(delay)

    def start_loop(self) -> None:
        with self._ctl:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._ctl:
            t = self._thread
            self._stop.set()
        if t and t.is_alive():
            t.join(timeout)
        with self._ctl:
            self._thread = None

    def resume_rules(self, interval: float | None = None) -> bool:
        """Start evaluating rules (optionally at a new interval).

        False if they were already active.
        """
        with self._ctl:
            if interval is not None:
                self.interval = interval
            if self._rules_active:
                return False
            self._rules_active = True
            return True

    def pause_rules(self) -> None:
        with self._ctl:
            self._rules_active = False

    def status(self) -> dict:
        alive = bool(self._thread and self._thread.is_alive())
        return {
            "running": self._rules_active,
            "interval": self.interval,
            "fetching": alive,
        }

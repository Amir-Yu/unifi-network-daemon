"""Controller Health: how well the UniFi controller is coping (spec §12).

Reads come only from the runner loop: on_step kicks the background monitor
and recomputes the verdict from in-memory data. The tab reads the same
in-memory data and never calls the controller.
"""

from datetime import datetime, timedelta

from app.extensions.base import Extension, Field
from app.extensions.controller_health.sparkline import sparkline
from app.extensions.controller_health.verdict import last_hour, p95, verdict

MIN_POLL_MINUTES = 2
# A gateway sample older than this many poll intervals is stale: the verdict
# ignores it (polls pause while stat/sta fails, so the last one can be old).
STALE_POLLS = 3


def _seconds(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}s"


def _uptime(seconds: int | None) -> str:
    if seconds is None:
        return "—"
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {rest // 60}m"


class ControllerHealthExtension(Extension):
    id = "controller-health"
    name = "Controller Health"
    description = "Watches how healthy the UniFi controller is"
    order = 60
    tab_template = "controller-health/tab.html"
    settings = [
        Field("poll_minutes", "number", "Poll every (minutes)", default=5, min=2),
        Field("notify_on_unhealthy", "bool", "Notify when unhealthy", default=False),
    ]

    def __init__(self, monitor, notifier=None):
        self.monitor = monitor  # HealthMonitor; owned here, not by Host
        self.notifier = notifier
        # One tuple, swapped whole: the web thread reads it without a lock.
        self._verdict = ("Unknown", "no data yet")

    def poll_seconds(self, state) -> float:
        try:
            minutes = float(self.setting(state, "poll_minutes"))
        except (TypeError, ValueError):
            minutes = 5
        return max(MIN_POLL_MINUTES, minutes) * 60

    def _is_stale(self, host, sample: dict) -> bool:
        max_age = timedelta(seconds=STALE_POLLS * self.poll_seconds(host.state))
        return self.monitor.now() - sample["at"] > max_age

    def _current(self, host) -> dict | None:
        """The latest gateway sample, or None when there is none or it is stale."""
        sample = self.monitor.latest()
        if sample is None or self._is_stale(host, sample):
            return None
        return sample

    def on_step(self, host) -> None:
        # No extra stat/device + stat/health reads while stat/sta keeps
        # failing; the verdict below still comes from the fetch timings.
        if not host.snapshot.struggling():
            self.monitor.poll_if_due(self.poll_seconds(host.state))
        old = self._verdict
        new = verdict(host.snapshot.timings(), self._current(host))
        self._verdict = new
        if old[0] == new[0]:
            return
        # Leaving Unknown is the first verdict after a start: stay silent for
        # Healthy/Strained (no entry on every restart), but a controller that
        # is already Unhealthy is logged and notified.
        if old[0] == "Unknown" and new[0] != "Unhealthy":
            return
        message = f"{new[0]}: {new[1]}"
        host.mutate(lambda: host.state.add_log(self._entry(message)))
        if "Unhealthy" in (old[0], new[0]) and self.setting(
            host.state, "notify_on_unhealthy"
        ):
            self._notify(new[0] == "Unhealthy", message)

    def _entry(self, message: str) -> dict:
        return {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "verb": "health_changed",
            "mac": "",
            "message": message,
            "rule": None,
            "ext": self.id,
        }

    def _notify(self, entering: bool, message: str) -> None:
        if self.notifier is None:
            return
        prefix = "Controller health" if entering else "Controller health recovered"
        try:
            self.notifier.send(f"{prefix}: {message}")
        except Exception as e:
            print(f"[ERROR] controller health notify failed: {e}")

    def status_line(self, host) -> str:
        return self._verdict[0]

    def tab_context(self, host, args: dict) -> dict:
        level, reason = self._verdict
        timings = host.snapshot.timings()
        samples = self.monitor.samples()
        latest = samples[-1] if samples else None
        recent = timings[-10:]
        return {
            "level": level,
            "reason": reason,
            "sample": latest,
            "sample_note": (
                f"sample from {latest['at']:%H:%M} (stale)"
                if latest is not None and self._is_stale(host, latest)
                else ""
            ),
            "uptime": _uptime(latest and latest["uptime_s"]),
            "fetch_last": _seconds(timings[-1][1] if timings else None),
            "fetch_p95": _seconds(p95([d for _, d, _ in last_hour(timings)])),
            "failures": sum(1 for _, _, ok in recent if not ok),
            "fetches": len(recent),
            "subsystems": self.monitor.subsystems(),
            "sparks": [
                ("Load (1 min)", sparkline([s["load1"] for s in samples])),
                ("Memory %", sparkline([s["mem_pct"] for s in samples])),
                ("Fetch time", sparkline([d for _, d, _ in timings])),
            ],
        }

"""Uptime Kuma: a dashboard tab for your Uptime Kuma monitors.

Read-only. Polls Kuma's Prometheus `/metrics` in the background (the web tab
never calls Kuma). Needs UPTIME_KUMA_URL and UPTIME_KUMA_API_KEY in the env.
"""

from app.extensions.base import Extension, Field

MIN_POLL_SECONDS = 15
ORDER = {"down": 0, "pending": 1, "maintenance": 2, "up": 3}


class UptimeKumaExtension(Extension):
    id = "uptime-kuma"
    name = "Uptime Kuma"
    description = "Shows the state of your Uptime Kuma monitors"
    order = 65
    tab_template = "uptime-kuma/tab.html"
    settings = [Field("poll_seconds", "number", "Poll every (seconds)", default=60, min=MIN_POLL_SECONDS)]

    def __init__(self, monitor, url: str = ""):
        self.monitor = monitor
        self.url = url

    def _interval(self, state) -> float:
        try:
            return max(MIN_POLL_SECONDS, float(self.setting(state, "poll_seconds")))
        except (TypeError, ValueError):
            return 60

    def on_step(self, host) -> None:
        self.monitor.poll_if_due(self._interval(host.state))

    def status_line(self, host) -> str:
        monitors, error, _ = self.monitor.snapshot()
        if not self.monitor.configured:
            return "Not configured"
        if error and not monitors:
            return "Unreachable"
        down = sum(1 for m in monitors if m["status"] == "down")
        return f"{down} down" if down else "All up"

    def tab_context(self, host, args: dict) -> dict:
        monitors, error, at = self.monitor.snapshot()
        monitors.sort(key=lambda m: (ORDER.get(m["status"], 9), m["name"].lower()))
        counts = {s: sum(1 for m in monitors if m["status"] == s) for s in ORDER}
        return {
            "configured": self.monitor.configured,
            "url": self.url,
            "monitors": monitors,
            "counts": counts,
            "error": error,
            "polled_at": at.strftime("%H:%M:%S") if at else "",
        }

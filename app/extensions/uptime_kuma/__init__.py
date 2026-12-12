import os

from app.extensions.uptime_kuma.extension import UptimeKumaExtension
from app.extensions.uptime_kuma.metrics import make_fetch
from app.extensions.uptime_kuma.monitor import KumaMonitor
from app.unifi_client import parse_verify


def make(deps):
    env = deps.get("env") or os.environ
    url = (env.get("UPTIME_KUMA_URL") or "").strip()
    key = (env.get("UPTIME_KUMA_API_KEY") or "").strip()
    if not url.startswith(("http://", "https://")) or not key:
        return UptimeKumaExtension(KumaMonitor(None))
    verify = parse_verify(env.get("UPTIME_KUMA_VERIFY_TLS") or "true")
    return UptimeKumaExtension(KumaMonitor(make_fetch(url, key, verify)), url)


__all__ = ["UptimeKumaExtension", "KumaMonitor", "make"]

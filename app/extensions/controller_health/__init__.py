from app.extensions.controller_health.extension import ControllerHealthExtension
from app.extensions.controller_health.monitor import HealthMonitor


def _never():
    return [], False


def make(deps):
    client = deps.get("client")
    if client is None:  # discovery without a controller (tests): never fetch
        monitor = HealthMonitor(_never, _never)
    else:
        monitor = HealthMonitor(client.get_devices_checked, client.get_health_checked)
    return ControllerHealthExtension(monitor, deps.get("notifier"))


__all__ = ["ControllerHealthExtension", "HealthMonitor", "make"]

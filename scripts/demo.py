"""Run the real dashboard on made-up data: no UniFi controller, no network scans.

    python scripts/demo.py            # http://127.0.0.1:8000  (password: demo-password-123)

Every device, MAC and IP below is invented. The controller client, the port
prober and the service fingerprinter are replaced by in-memory fakes; nothing
is sent anywhere and nothing is blocked.
"""

import math
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.main as main  # noqa: E402
from app.service_probe import ServiceProber  # noqa: E402
from app.extensions.self_hosted.fingerprint import Fingerprinter  # noqa: E402

GB = 1024**3


def _c(i, name, ip, oui, wired=False, signal=None, net="Home", up=0.0, down=0.0, **kw):
    return {
        "_id": f"u{i}", "user_id": f"u{i}", "mac": f"02:00:5e:10:00:{i:02x}",
        "name": name, "hostname": kw.pop("hostname", name.lower().replace(" ", "-")),
        "ip": ip, "oui": oui, "is_wired": wired, "signal": signal,
        "last_connection_network_name": net, "network": net,
        "tx_bytes": int(up * GB), "rx_bytes": int(down * GB), **kw,
    }


CLIENTS = [
    _c(1, "Living Room TV", "192.168.88.21", "Samsung Electronics", signal=-58, up=0.2, down=41.5),
    _c(2, "Alex iPhone", "192.168.88.30", "Apple, Inc.", signal=-47, up=1.4, down=6.2),
    _c(3, "Work Laptop", "192.168.88.31", "Dell Inc.", signal=-52, up=3.1, down=12.8),
    _c(4, "Guest Phone", "192.168.88.90", "Google, Inc.", signal=-66, net="Guest", up=0.1, down=0.9),
    _c(5, "Shelly Plug", "192.168.88.51", "Espressif Inc.", signal=-71, up=0.0, down=0.0, hostname="shellyplug-s-A1B2C3"),
    _c(6, "Shelly Dimmer", "192.168.88.52", "Espressif Inc.", signal=-69, up=0.0, down=0.0, hostname="shellydimmer2-D4E5F6"),
    _c(7, "Garage Camera", "192.168.88.61", "Reolink Innovation", wired=True, net="IoT", up=22.0, down=0.4, hostname="reolink-garage"),
    _c(8, "Doorbell Camera", "192.168.88.62", "Reolink Innovation", wired=True, net="IoT", up=19.4, down=0.3, hostname="reolink-door"),
    _c(9, "Home Server", "192.168.88.10", "Intel Corporate", wired=True, net="Servers", up=88.0, down=140.0, hostname="homeserver"),
    _c(10, "Media Box", "192.168.88.11", "Raspberry Pi Trading", wired=True, net="Servers", up=210.0, down=15.0, hostname="docker-jellyfin"),
    _c(11, "Metrics Box", "192.168.88.12", "Raspberry Pi Trading", wired=True, net="Servers", up=4.0, down=9.0, hostname="docker-grafana"),
    _c(12, "Smart Hub", "192.168.88.13", "Espressif Inc.", wired=True, net="Servers", up=1.0, down=2.0, hostname="homeassistant"),
    _c(13, "Kid Tablet", "192.168.88.40", "Amazon Technologies", signal=-55, up=0.6, down=18.0, hostname="kid-tablet"),
    _c(14, "Unknown iPhone", "192.168.88.77", "Apple, Inc.", signal=-61, up=0.1, down=0.3, hostname="iphone"),
]
BLOCKED = [
    {"_id": "b1", "mac": "02:00:5e:20:00:01", "blocked": True, "name": "Old Android Phone",
     "last_ip": "192.168.88.88", "last_connection_network_name": "Guest"},
    {"_id": "b2", "mac": "02:00:5e:20:00:02", "blocked": True, "hostname": "unknown-device",
     "last_ip": "192.168.88.89", "last_connection_network_name": "Home"},
]
# ip -> {port: (scheme, page title)}  what the fake network "answers"
SERVICES = {
    "192.168.88.10": {8080: ("http", "Portainer")},
    "192.168.88.11": {8096: ("http", "Jellyfin")},
    "192.168.88.12": {3000: ("http", "Grafana")},
    "192.168.88.13": {8123: ("http", "Home Assistant")},
    "192.168.88.61": {80: ("http", "")},
    "192.168.88.62": {80: ("http", "")},
    "192.168.88.51": {80: ("http", "Shelly")},
}
GATEWAY = {
    "type": "udm", "uptime": 1_036_800,
    "system-stats": {"cpu": "9.4", "mem": "47.1"},
    "sys_stats": {"loadavg_1": "0.31", "loadavg_5": "0.27", "loadavg_15": "0.22"},
}
HEALTH = [{"subsystem": s, "status": "ok"} for s in ("wlan", "wan", "www", "lan", "vpn")]


class FakeClient:
    def __init__(self, *a, **kw):
        self.verify = True

    def get_clients_checked(self):
        return [dict(c) for c in CLIENTS], True

    def get_clients(self):
        return self.get_clients_checked()[0]

    def get_blocked_checked(self):
        return [dict(b) for b in BLOCKED], True

    def get_devices_checked(self):
        return [GATEWAY], True

    def get_health_checked(self):
        return HEALTH, True

    def block(self, mac): return True
    def unblock(self, mac): return True
    def kick(self, mac): return True
    def forget(self, mac): return True
    def rename(self, user_id, name): return True


def fake_prober(**kw):
    kw["connect"] = lambda ip, port, timeout: port in SERVICES.get(ip, {})
    kw["detect_tls"] = lambda ip, port, *a: False
    return ServiceProber(**kw)


def fake_fingerprinter(sigs, **kw):
    def fetch(url, timeout):
        host, port = url.split("//")[1].split("/")[0].rsplit(":", 1)
        title = SERVICES.get(host, {}).get(int(port), ("http", ""))[1]
        return 200, {}, f"<html><title>{title}</title></html>".encode()

    return Fingerprinter(sigs, fetch=fetch, **kw)


def main_demo():
    state_dir = tempfile.mkdtemp(prefix="unifi-demo-")
    env = {
        "UNIFI_TOKEN": "demo", "UI_PASSWORD": "demo-password-123", "DRY_RUN": "true",
        "STATE_PATH": f"{state_dir}/state.json", "CHECK_INTERVAL": "30",
        "RULES_PATH": str(Path(__file__).resolve().parent.parent / "rules.yml"),
        "ALLOWED_IPHONES": "02:00:5e:10:00:02",
    }
    os.environ.update(env)
    main.UnifiClient, main.ServiceProber, main.Fingerprinter = (
        FakeClient, fake_prober, fake_fingerprinter,
    )
    host = main.build_host(env)
    # Give Controller Health a believable last couple of hours to draw.
    mon = host.registry.get("controller-health").monitor
    now = datetime.now()
    for i in range(24):
        mon._samples.append({
            "at": now - timedelta(minutes=5 * (24 - i)),
            "cpu_pct": round(9 + 4 * math.sin(i / 3), 1), "mem_pct": round(47 + 2 * math.sin(i / 5), 1),
            "load1": round(0.3 + 0.1 * math.sin(i / 2.5), 2), "load5": 0.27, "load15": 0.22,
            "uptime_s": 1_036_800 - 300 * (24 - i),
        })
    mon._subsystems = [{"subsystem": h["subsystem"], "status": "ok"} for h in HEALTH]

    import uvicorn
    from app.web.app import create_app

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"Demo dashboard: http://127.0.0.1:{port}  (any username, password: demo-password-123)")
    uvicorn.run(create_app(host, autostart=True, interval=30), host="127.0.0.1", port=port)


if __name__ == "__main__":
    main_demo()

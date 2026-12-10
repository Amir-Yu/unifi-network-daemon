"""Self-Hosted: names the service behind each LAN IP and groups them by host.

Reads only caches: Web Ports' prober supplies open ports, the Fingerprinter
supplies what each port says about itself, identify() decides the name.
"""

from app.core.ui_state import UiState
from app.extensions.base import Column, Extension, Field, RowAction
from app.core.group_match import match_group
from app.extensions.self_hosted.identify import (
    GENERIC_PORTS,
    LEVELS,
    UNKNOWN,
    Service,
    Signals,
    identify,
)

import re

MAX_LABEL = 64
SERVERS = "servers"  # keys pinned as servers by the owner
# Container and hypervisor MAC prefixes: a device with one is a guest on a
# host, i.e. a server-ish thing even if it only serves port 80.
VIRTUAL_MACS = ("02:42:", "52:54:00", "bc:24:11", "00:0c:29", "00:50:56",
                "00:05:69", "08:00:27", "00:15:5d", "00:16:3e")
DEFAULT_EXCLUDED = ("reolink, hikvision, dahua, axis, camera, doorbell, printer, "
                    "epson, brother, canon, hewlett, roku, sonos, tuya, espressif")
_MACLIKE = re.compile(r"^[0-9a-f]{2}([:-][0-9a-f]{2}){5}$", re.I)
UNGROUPED = "Ungrouped"
LABELS = "labels"


class SelfHostedExtension(Extension):
    id = "self-hosted"
    name = "Self-Hosted"
    description = "Names the services on your LAN and groups them by host"
    order = 70
    settings = [
        Field("fingerprint_ttl_minutes", "number", "Fingerprint cache (minutes)",
              "How long a service's identity is trusted before it is checked again.",
              default=60, min=5),
        Field("excluded", "text", "Never treat as servers (vendors or names)",
              "Comma-separated words matched against a device's vendor, name and "
              "hostname. A device you mark as a server is never excluded.",
              default=DEFAULT_EXCLUDED),
        Field("group_by", "choice", "Group services by",
              "Host group uses your Clients group rules; Device lists each "
              "device's services together.",
              default="group", choices=(("group", "Host group"), ("device", "Device name"))),
    ]
    tab_template = "self-hosted/tab.html"

    def __init__(self, prober=None, fingerprinter=None, signatures=()):
        self.prober = prober
        self.fingerprinter = fingerprinter
        self.signatures = list(signatures)

    # --- lookup ---------------------------------------------------------

    @staticmethod
    def label_key(client: dict) -> str:
        return (client.get("mac") or "").lower() or (client.get("ip") or "")

    def labels(self, host) -> dict:
        value = host.state.ext_setting(self.id, LABELS, {})
        return value if isinstance(value, dict) else {}

    def pinned(self, host, client: dict) -> bool:
        return self.label_key(client) in self._pins(host)

    def _pins(self, host) -> list:
        value = host.state.ext_setting(self.id, SERVERS, [])
        return value if isinstance(value, list) else []

    def _denied(self, host, client: dict) -> bool:
        terms = [t.strip().lower() for t in
                 str(self.setting(host.state, "excluded") or "").split(",") if t.strip()]
        text = " ".join(str(client.get(k) or "") for k in ("oui", "name", "hostname")).lower()
        return any(t in text for t in terms)

    @staticmethod
    def _virtual(client: dict) -> bool:
        return (client.get("mac") or "").lower().startswith(VIRTUAL_MACS)

    @staticmethod
    def _wired_and_named(client: dict) -> bool:
        name = str(client.get("name") or client.get("hostname") or "").strip()
        return bool(client.get("is_wired")) and bool(name) and not _MACLIKE.match(name)

    @staticmethod
    def _non_generic(found: list[dict]) -> bool:
        return any(s["port"] not in GENERIC_PORTS for s in found)

    def _open_ports(self, host, client: dict) -> list[dict]:
        """Open web ports of a *suspected server*, else []. Only suspects get the
        wide scan; of those, only pinned or virtual devices or ones with a
        non-generic open port are listed: a printer on port 80 is not a server."""
        ip = client.get("ip")
        if not ip or self.prober is None or not host.registry.is_enabled("web-ports"):
            return []
        pinned = self.pinned(host, client)
        if not pinned and self._denied(host, client):
            return []
        virtual = self._virtual(client)
        basic = self.prober.lookup(ip)  # Web Ports' cheap scan, already cached
        if not (pinned or virtual or self._wired_and_named(client) or self._non_generic(basic)):
            return []
        found = self.prober.lookup(ip, True)
        return found if (pinned or virtual or self._non_generic(found)) else []

    def services(self, host, client: dict) -> list[Service]:
        found = self._open_ports(host, client)
        if not found:
            return []
        ip = client["ip"]
        labels = self.labels(host)
        dev = self.label_key(client)
        name = client.get("name") or client.get("hostname") or ""
        out = []
        for svc in found:
            sig = None
            if self.fingerprinter is not None:
                sig = self.fingerprinter.lookup(ip, svc["port"], svc["scheme"])
            # a label belongs to one service (device + port); an older
            # device-wide label only applies when the device has a single one
            label = labels.get(f"{dev}:{svc['port']}") or (
                labels.get(dev) if len(found) == 1 else None)
            out.append(identify(ip, sig or Signals(svc["port"], svc["scheme"]),
                                self.signatures, hostname=name, label=label))
        return out

    @staticmethod
    def device_name(client: dict) -> str:
        return client.get("name") or client.get("hostname") or client.get("mac") or client.get("ip") or UNGROUPED

    def _group(self, host, client: dict) -> str:
        rules = UiState(host.state).group_rules()
        return match_group(client, rules) or UNGROUPED

    @staticmethod
    def _best(services: list[Service]) -> Service | None:
        return max(services, default=None,
                   key=lambda s: (LEVELS.index(s.confidence), s.name != UNKNOWN))

    # --- contributions --------------------------------------------------

    def client_columns(self, host) -> list[Column]:
        return [Column("service", "Service", "self-hosted/col_service.html"),
                Column("host", "Host", "self-hosted/col_host.html")]

    def annotate(self, host, client: dict) -> dict:
        best = self._best(self.services(host, client))
        return {"service": best, "host_group": self._group(host, client) if best else ""}

    def row_actions(self, host, client: dict) -> list[RowAction]:
        if not self.label_key(client):
            return []
        return [RowAction("Unmark server" if self.pinned(host, client) else "Mark as server", "server")]

    def on_step(self, host) -> None:
        if self.fingerprinter is not None:
            minutes = self.setting(host.state, "fingerprint_ttl_minutes") or 60
            self.fingerprinter.set_ttl(float(minutes) * 60)

    def status_line(self, host) -> str:
        n = sum(1 for c in host.clients() for s in self.services(host, c)
                if s.name != UNKNOWN)
        return f"{n} services identified"

    def handle(self, host, command, payload) -> dict:
        if command == "server":
            return self._toggle_server(host, payload)
        if command != "label":
            return super().handle(host, command, payload)
        key = str(payload.get("mac") or "").strip().lower() or str(payload.get("ip") or "").strip()
        if not key:
            raise ValueError("mac or ip is required")
        port = str(payload.get("port") or "").strip()
        if port:
            key = f"{key}:{port}"
        label = str(payload.get("label") or "").strip()[:MAX_LABEL]

        def save():
            labels = dict(self.labels(host))
            if label:
                labels[key] = label
            else:
                labels.pop(key, None)
            host.state.set_ext_setting(self.id, LABELS, labels)
            return {"ok": True, "label": label}

        return host.mutate(save)

    def _toggle_server(self, host, payload) -> dict:
        key = str(payload.get("mac") or "").strip().lower() or str(payload.get("ip") or "").strip()
        if not key:
            raise ValueError("mac or ip is required")

        def toggle():
            pins = [k for k in self._pins(host) if k != key]
            on = len(pins) == len(self._pins(host))
            host.state.set_ext_setting(self.id, SERVERS, pins + [key] if on else pins)
            return {"ok": True, "server": on}

        return host.mutate(toggle)

    # --- the tab --------------------------------------------------------

    def tab_context(self, host, args) -> dict:
        web_ports_on = host.registry.is_enabled("web-ports")
        by_device = self.setting(host.state, "group_by") == "device"
        groups: dict[str, list[dict]] = {}
        unknown = 0
        for c in host.clients():
            for s in self.services(host, c):
                unknown += s.name == UNKNOWN
                groups.setdefault(self.device_name(c) if by_device else self._group(host, c), []).append(
                    {"c": c, "s": s, "key": self.label_key(c),
                     "is_mac": bool(c.get("mac"))})
        ordered = []
        for name in sorted(groups, key=lambda n: (n == UNGROUPED, n.casefold())):
            rows = sorted(groups[name], key=lambda r: (r["s"].name != UNKNOWN,
                                                      r["s"].name.casefold()))
            ordered.append({"name": name, "rows": rows})
        return {"groups": ordered, "web_ports_on": web_ports_on, "unknown": unknown}

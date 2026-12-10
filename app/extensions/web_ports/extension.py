"""Web Ports: finds web UIs on LAN devices so the dashboard can link them."""

from app.extensions.base import Column, Extension, Field


class WebPortsExtension(Extension):
    id = "web-ports"
    name = "Web Ports"
    description = "Finds web UIs on devices"
    order = 50
    settings = [
        Field(
            "extended",
            "bool",
            "Extended port scan",
            "Also look for self-hosted UIs (Grafana, Plex, Portainer, Proxmox, "
            "*arr apps…) on ~25 more ports. Slower to fill in; off = ports 80, "
            "443, 8080, 8443, 8123, 8000, 5000 only.",
            default=False,
        )
    ]
    tab_template = "web-ports/tab.html"

    def __init__(self, prober=None):
        self.prober = prober  # optional ServiceProber

    def client_columns(self, host) -> list[Column]:
        return [Column("web", "Web", "web-ports/col_web.html")]

    def annotate(self, host, client: dict) -> dict:
        # Read by col_web.html here and by the Clients IP cell (its link).
        return {"services": self.services(client, self.extended(host))}

    def extended(self, host) -> bool:
        return bool(self.setting(host.state, "extended"))

    def services(self, client: dict, extended: bool = False) -> list[dict]:
        """Cached web services for the client's IP (schedules a probe)."""
        if self.prober is None:
            return []
        return self.prober.lookup(client.get("ip"), extended)

    def tab_context(self, host, args) -> dict:
        ext = self.extended(host)
        found = []
        for c in host.clients():
            svcs = self.services(c, ext)
            if svcs:
                found.append({"c": c, "services": svcs})
        found.sort(key=lambda f: -len(f["services"]))
        return {"found": found, "extended": ext}

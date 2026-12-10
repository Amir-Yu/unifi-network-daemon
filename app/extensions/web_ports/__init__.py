from app.extensions.web_ports.extension import WebPortsExtension


def make(deps):
    return WebPortsExtension(deps.get("prober"))


__all__ = ["WebPortsExtension", "make"]

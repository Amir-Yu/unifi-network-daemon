"""iPhone Guard: blocks iPhones that are not on the allowed list."""

import re

from app.core.presence import roster
from app.extensions.base import Extension, Field, RowAction
from app.rules import Action, is_iphone

ALLOWED = "allowed_iphones"
_MAC_RE = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")


def _mac(client: dict) -> str:
    return (client.get("mac") or "").lower()


def _valid_mac(value) -> str:
    """Six colon-separated hex pairs, any case; returned lowercase."""
    mac = value.strip().lower() if isinstance(value, str) else ""
    if not _MAC_RE.fullmatch(mac):
        raise ValueError(f"not a MAC address: {value!r}")
    return mac


class IphoneGuardExtension(Extension):
    id = "iphone-guard"
    name = "iPhone Guard"
    description = "Blocks iPhones that are not on the allowed list"
    order = 40
    settings = [
        Field(ALLOWED, "mac_list", "Allowed iPhones", "MACs exempt from this guard.")
    ]
    tab_template = "iphone-guard/tab.html"

    def allowed(self, state) -> list[str]:
        return [m.lower() for m in self.setting(state, ALLOWED) or []]

    # --- engine -----------------------------------------------------------

    def watches(self, ctx) -> list[str]:
        # The guard's domain is the phones it protects, so their comings and
        # goings are what belong in this tab.
        return self.allowed(ctx.state)

    def tick(self, clients, ctx) -> list[Action]:
        allowed = set(self.allowed(ctx.state))
        actions = []
        for client in clients:
            mac = _mac(client)
            # Already handled. Without this the guard re-reports and
            # re-notifies the same device on every tick (every 30s live).
            # A block someone lifted by hand in UniFi is a decision: leave
            # that device alone until the release is cleared.
            if (
                not mac
                or ctx.state.is_blocked(mac)
                or ctx.state.is_released(mac)
                or client.get("blocked") is True
            ):
                continue
            # Randomized MACs alone are not a signal: macOS, routers and
            # plenty of IoT randomize too. Require iPhone identity.
            if not is_iphone(client) or mac in allowed:
                continue
            hostname = client.get("hostname") or "?"
            actions += [
                Action(
                    "report",
                    mac,
                    f"{self.name}: unknown device {hostname} ({mac}) — blocking",
                ),
                Action("block", mac),
                Action("notify", mac, f"{self.name} blocked {mac}"),
            ]
        return actions

    # --- contributions to other views ------------------------------------

    def row_actions(self, host, client) -> list[RowAction]:
        if is_iphone(client) and _mac(client) not in self.allowed(host.state):
            return [RowAction("Allow", "allow")]
        return []

    def badges(self, host, client) -> list[str]:
        return ["allowed iPhone"] if _mac(client) in self.allowed(host.state) else []

    def handle(self, host, command, payload) -> dict:
        if command != "allow":
            return super().handle(host, command, payload)
        mac = _valid_mac(payload.get("mac"))

        def allow():
            allowed = self.allowed(host.state)
            if mac not in allowed:
                allowed.append(mac)
            host.state.set_ext_setting(self.id, ALLOWED, allowed)
            return {"allowed": allowed}

        return host.mutate(allow)

    def status_line(self, host) -> str:
        return f"{len(self.allowed(host.state))} iPhones allowed"

    def tab_context(self, host, args) -> dict:
        allowed = self.allowed(host.state)
        return {
            "allowed": allowed,
            "watched": roster(allowed, host.clients(), host.state.device_names),
            "log": host.state.log_for(self.id),
        }

"""Blocked: manual block/unblock, expiry of blocks on randomized MACs, and
reconciling the daemon's block annotations with UniFi.

The engine carries out the `expire` actions this extension emits (unblock,
then forget the client on the controller unless it is online) and its
`release` actions (mark a block lifted by hand in UniFi as released).
"""

from datetime import datetime, timedelta

from app.core.macs import normalize_mac
from app.core.ui_state import UiState
from app.extensions.base import Column, Extension, Field, RowAction
from app.extensions.blocked import listing
from app.rules import Action, is_randomized_mac

TTL = "ttl_days"
# A randomized (private) MAC is throwaway: iOS rotates it, so a block on one
# protects nothing after a while but stays in the controller's blocked list,
# which UniFi re-provisions to every AP. Forget such blocks after this long.
DEFAULT_TTL_DAYS = 7
# Cap unblock-sta calls per tick so a large backlog drains gradually instead
# of hammering the controller with one provisioning burst.
MAX_EXPIRE_PER_TICK = 10


def _mac(value) -> str:
    return str(value or "").strip().lower()


class BlockedExtension(Extension):
    id = "blocked"
    name = "Blocked"
    description = "Manual blocks and expiry of blocks on randomized MACs"
    core = True
    order = 20
    tab_template = "blocked/tab.html"

    def __init__(self, default_ttl_days=DEFAULT_TTL_DAYS):
        self.settings = [
            Field(
                TTL,
                "number",
                "Forget blocks on randomized MACs after (days)",
                default=default_ttl_days,
                min=0,
            )
        ]

    def ttl_days(self, state):
        """Days until a randomized-MAC block expires; 0 means never."""
        return self.setting(state, TTL) or 0

    def expires(self, state, mac):
        """When the block on `mac` expires, or None (not blocked / never)."""
        since, ttl = state.blocked_since(mac), self.ttl_days(state)
        if since is None or not ttl or not is_randomized_mac(mac):
            return None
        return since + timedelta(days=ttl)

    # --- engine -----------------------------------------------------------

    def tick(self, clients, ctx) -> list[Action]:
        """Reconcile with UniFi, then expire old randomized-MAC blocks.

        Nothing is inferred from a failed fetch: its rows are empty, so a
        device due to expire might be online, and none can be reconciled.
        UniFi's blocked list has its own fetch and is checked on its own.
        """
        remote = self._missing_upstream(ctx)
        if not ctx.fetch_ok:
            return remote
        seen = self._released(clients, ctx)
        macs = {a.mac for a in seen}
        return seen + [a for a in remote if a.mac not in macs] + self._expired(ctx)

    def _missing_upstream(self, ctx) -> list[Action]:
        """Daemon blocks absent from UniFi's blocked list: lifted by hand.

        Only a successful fetch counts (its as-of time is set), and only
        blocks made a grace period before that fetch, which a block made
        just before it may not have reached yet. An empty list while the
        daemon holds blocks is suspect (a healthy controller listed 18), so
        it releases nothing.
        """
        rows, as_of = ctx.remote_blocked or ([], None)
        if as_of is None or not rows:
            return []
        listed = {_mac(r.get("mac")) for r in rows}
        cutoff = as_of - ctx.release_grace
        return [
            Action("release", mac, "not in UniFi's blocked list")
            for mac, a in sorted(ctx.state.active_blocks().items())
            if mac not in listed and a["since"] <= cutoff
        ]

    def _released(self, clients, ctx) -> list[Action]:
        """Blocks someone lifted by hand in UniFi.

        A daemon-blocked MAC that stat/sta reports online with `blocked`
        false was unblocked in UniFi. That is a decision, so the block is
        marked released and nothing re-blocks it until the user clears it.
        A block younger than the grace may simply not have propagated yet.
        """
        cutoff = ctx.now - ctx.release_grace
        out = []
        for client in clients:
            mac = _mac(client.get("mac"))
            a = ctx.state.annotation(mac) if mac else None
            if (
                client.get("blocked") is False
                and a
                and not a["released"]
                and a["since"] <= cutoff
            ):
                out.append(Action("release", mac, "unblocked by hand in UniFi"))
        return out

    def _expired(self, ctx) -> list[Action]:
        """Expire blocks on randomized MACs older than the TTL, oldest first.

        Only blocks the daemon holds expire: released and external ones
        never do. Burned-in hardware addresses (curfew rules, manual blocks
        of a known device) never expire either. If an expired MAC shows up
        again, the rule that blocked it simply blocks it again.
        """
        ttl = self.ttl_days(ctx.state)
        if ctx.dry_run or not ttl:
            return []
        cutoff = ctx.now - timedelta(days=ttl)
        due = sorted(
            (a["since"], mac)
            for mac, a in ctx.state.active_blocks().items()
            if a["since"] <= cutoff and is_randomized_mac(mac)
        )[:MAX_EXPIRE_PER_TICK]
        return [
            Action(
                "expire",
                mac,
                f"block on randomized MAC expired (blocked {since:%Y-%m-%d})",
                rule="expiry",
            )
            for since, mac in due
        ]

    # --- commands -----------------------------------------------------------

    def handle(self, host, command, payload) -> dict:
        if command not in ("block", "unblock", "clear_released"):
            return super().handle(host, command, payload)
        mac = normalize_mac(payload.get("mac"))

        def run():
            # Manual actions run for real regardless of DRY_RUN. A manual
            # block is a decision too: it replaces any released annotation.
            if command == "clear_released":
                ok = host.state.clear_released(mac)
                if ok:
                    host.state.add_log(
                        _entry("released_cleared", mac, "release cleared")
                    )
                return ok
            if command == "block":
                ok = host.client.block(mac)
                if ok:  # a rejected block must not look like one in force
                    host.state.mark_blocked(mac, "manual")
            else:
                upstream = listing.blocked_upstream(host, mac)
                ok = host.client.unblock(mac)
                if ok:  # a failed unblock leaves the block, and its owner, as is
                    # Released manually: no automation blocks it again until
                    # the user clicks Re-block or Clear. An external UniFi
                    # block gets a manual annotation so the release sticks;
                    # a MAC UniFi never blocked gets no annotation at all.
                    if host.state.annotation(mac) is None and upstream:
                        host.state.mark_blocked(mac, "manual")
                    if host.state.annotation(mac) is not None:
                        host.state.mark_released(mac)
            host.state.add_log(manual_entry(command, mac))
            return ok

        ok = host.mutate(run)
        cache = getattr(host, "remote_blocked", None)
        if ok and command != "clear_released" and cache is not None:
            cache.request_refresh()  # the tab catches up within one step
        return {"ok": ok}

    # --- views ------------------------------------------------------------

    def rows(self, host) -> list[dict]:
        """Every MAC this daemon has blocked, newest first, with expiry.

        Includes blocks released by hand in UniFi (`released` true), which
        stay listed until the user clears them.
        """
        state = host.state
        rows = [
            {
                "mac": mac,
                "name": state.device_names.get(mac, mac),
                "randomized": is_randomized_mac(mac),
                "since": a["since"],
                "expires": self.expires(state, mac),
                "by": a["by"],
                "released": a["released"],
            }
            for mac, a in listing.blocked_copy(host).items()
        ]
        rows.sort(key=lambda r: r["since"], reverse=True)
        return rows

    def client_columns(self, host) -> list[Column]:
        return [
            Column("blocked", "Blocked", "blocked/col_blocked.html"),
            Column("expires", "Expires", "blocked/col_expires.html"),
        ]

    def row_actions(self, host, client) -> list[RowAction]:
        # `blocked` is UniFi's word on an offline row from its blocked list.
        if host.state.is_blocked(_mac(client.get("mac"))) or client.get("blocked"):
            return [RowAction("Unblock", "unblock")]
        return [RowAction("Block", "block")]

    def status_line(self, host) -> str:
        return f"{len(listing.active(listing.blocked_copy(host)))} blocked"

    def tab_context(self, host, args) -> dict:
        view = UiState(host.state).view(self.id)
        rows, as_of = listing.joined_rows(self, host)
        released = [
            {**r, "by_label": listing.by_label(host, r["by"])}
            for r in self.rows(host)
            if r["released"]
        ]
        return {
            "blocked": listing.sort_rows(rows, view),
            "columns": listing.COLUMNS,
            "view": view,
            "as_of": as_of,
            "released": released,
            "ttl": self.ttl_days(host.state),
            "log": host.state.log_for(self.id),
        }


def manual_entry(verb, mac) -> dict:
    """Log entry for a manual block/unblock/kick from the dashboard."""
    return _entry(f"manual_{verb}", mac, "manual")


def _entry(verb, mac, message) -> dict:
    return {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "verb": verb,
        "mac": mac,
        "message": message,
        "rule": "manual",
        "ext": BlockedExtension.id,
    }

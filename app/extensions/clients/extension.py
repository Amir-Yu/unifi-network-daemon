"""Clients: the lookup-first device table, and the manual kick.

The table is built from every enabled extension's contributions (columns,
row actions, badges) and the server-saved view (search, sort, grouping,
collapsed groups, visible columns). It reads only the snapshot.
"""

from datetime import datetime

from app.core.macs import normalize_mac
from app.core.ui_state import UiState
from app.extensions.base import Column, Extension, RowAction
from app.extensions.clients import groups as grp
from app.extensions.clients.view import (
    CORE_COLUMNS,
    display_name,
    fmt_bytes,
    group_rows,
    offline_rows,
    search,
    signal_label,
    sort_rows,
)

VIEW = "clients"
# Core columns that lead the table; extension columns follow, then the rest.
_LEAD = ("name", "ip", "mac", "tags")
_TAIL = ("network", "traffic", "signal")
MAX_NAME = 64  # matches the rename input's maxlength
RENAME_FAILED = "UniFi did not confirm the rename (timeout or error). Try again."
_GROUP_EDITS = {
    "group_add": grp.add_rule,
    "group_delete": grp.delete_rule,
    "group_move": grp.move_rule,
}


class ClientsExtension(Extension):
    id = "clients"
    name = "Clients"
    description = "The device table"
    core = True
    order = 10
    tab_template = "clients/tab.html"

    def handle(self, host, command, payload) -> dict:
        edit = _GROUP_EDITS.get(command)
        if edit is not None:
            ui = UiState(host.state)
            # Saving needs the host lock like every other state write.
            host.mutate(lambda: ui.set_group_rules(edit(ui.group_rules(), payload)))
            return {"ok": True}
        if command == "rename":
            return self._rename(host, payload)
        if command != "kick":
            return super().handle(host, command, payload)
        mac = normalize_mac(payload.get("mac"))

        def kick():
            # Manual actions run for real regardless of DRY_RUN.
            ok = host.client.kick(mac)
            host.state.add_log(
                {
                    "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "verb": "manual_kick",
                    "mac": mac,
                    "message": "manual",
                    "rule": "manual",
                    "ext": self.id,
                }
            )
            return ok

        return {"ok": host.mutate(kick)}

    def _rename(self, host, payload) -> dict:
        mac, name = normalize_mac(payload.get("mac")), payload.get("name")
        if not isinstance(name, str):
            raise ValueError("name must be a string")
        name = name.strip()
        if len(name) > MAX_NAME:  # the form caps it too; never trust that
            raise ValueError(f"name must be at most {MAX_NAME} characters")
        # An offline device is found in UniFi's blocked list (the cache).
        remote = host.remote_blocked.get()[0] if host.remote_blocked else []
        row = next(
            (
                r
                for r in host.snapshot.rows() + remote
                if str(r.get("mac") or "").lower() == mac
            ),
            None,
        )
        user_id = row and (row.get("user_id") or row.get("_id"))
        if not user_id:
            raise ValueError("device not found")
        # The controller is slow (30s): never hold host.lock across the call.
        if not host.client.rename(user_id, name):
            return {"ok": False, "error": RENAME_FAILED}
        host.snapshot.patch(mac, name=name)
        if host.remote_blocked:
            host.remote_blocked.patch(mac, name=name)
        entry = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "verb": "manual_rename",
            "mac": mac,
            "message": f"renamed to {name!r}" if name else "name cleared",
            "rule": "manual",
            "ext": self.id,
        }
        host.mutate(lambda: host.state.add_log(entry))
        return {"ok": True, "error": None}

    def row_actions(self, host, client) -> list[RowAction]:
        return [] if client.get("offline") else [RowAction("Kick", "kick")]

    # --- the table ----------------------------------------------------------

    def available_columns(self, host) -> list[Column]:
        """Core columns plus those of every enabled extension, in table order."""
        extra = [
            col
            for ext in host.registry.enabled()
            for col in ext.client_columns(host)
            if col.key not in CORE_COLUMNS
        ]
        return (
            [CORE_COLUMNS[k] for k in _LEAD] + extra + [CORE_COLUMNS[k] for k in _TAIL]
        )

    def tab_context(self, host, args) -> dict:
        ui = UiState(host.state)
        view = ui.view(VIEW)
        available = self.available_columns(host)
        wanted = view["columns"]
        columns = [c for c in available if wanted is None or c.key in wanted]
        sortable = {c.key: c for c in columns if c.sort_key is not None}
        sort_col = sortable.get(view["sort"], CORE_COLUMNS["name"])
        view["sort"] = sort_col.key  # what the headers show as sorted

        clients = host.clients()
        remote, as_of = host.remote_blocked.get() if host.remote_blocked else ([], None)
        if view["show_offline"] and as_of is not None:
            clients += offline_rows(remote, clients)
        rows = sort_rows(
            search(clients, view["filter"]), sort_col.sort_key, view["dir"] == "desc"
        )
        grouped = view["group_by"] != "none"
        collapsed = view["collapsed"] if grouped else []
        exts = host.registry.enabled()
        groups = [
            {
                "name": g.name,
                "count": len(g.rows),
                "rows": []
                if g.name in collapsed
                else [self._row(host, exts, c) for c in g.rows],
            }
            for g in group_rows(rows, view["group_by"], ui.group_rules())
        ]
        return {
            "groups": groups,
            "grouped": grouped,
            "columns": columns,
            "available": available,
            "view": view,
            "status": host.snapshot.status(),
            "remote_as_of": as_of,  # None hides the offline toggle
            "collapsed": collapsed,
            "shown": len(rows),
            "total": len(clients),
            "rules": ui.group_rules(),
            "suggestions": [
                {"prefix": p, "name": p.capitalize(), "count": n}
                for p, n in grp.suggest_prefixes(clients, ui.group_rules())
            ],
        }

    def _row(self, host, exts, client: dict) -> dict:
        mac = str(client.get("mac") or "").lower()
        c = {**client, "mac": mac}  # every extension hook sees a lowercase MAC
        for e in exts:  # declarative extras, e.g. Web Ports' `services`
            c.update(e.annotate(host, c))
        c["mac"] = mac  # an annotation may add fields, never re-key the row
        name, named = display_name(c)
        return {
            "c": c,
            "mac": mac,
            "name": name,
            "named": named,
            "can_rename": bool(c.get("user_id") or c.get("_id")),
            "traffic": fmt_bytes(CORE_COLUMNS["traffic"].sort_key(c)),
            "signal": signal_label(c.get("signal")),
            "badges": [b for e in exts for b in e.badges(host, c)],
            "actions": [
                {
                    "ext": e.id,
                    "label": a.label,
                    "command": a.command,
                    "confirm": a.confirm,
                }
                for e in exts
                for a in e.row_actions(host, c)
            ],
        }

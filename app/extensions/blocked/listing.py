"""The Blocked tab's table: UniFi's blocked list joined with annotations.

UniFi's list (the remote cache) says what is blocked; the daemon's
annotations say who blocked it and since when. A block the daemon made
after the cache's last fetch is listed too, so a fresh block never seems
to vanish. The only reads are the cache and State (copied under host.lock).
"""

from app.extensions.base import Column
from app.rules import is_randomized_mac

EXTERNAL = "UniFi / external"
_FIXED = {"manual": "Manual", "unknown": "Daemon (before upgrade)"}


def by_label(host, by) -> str:
    """Who made a block: an extension's display name, Manual, or external."""
    if by is None:
        return EXTERNAL
    if by in _FIXED:
        return _FIXED[by]
    ext = host.registry.get(by) if host.registry else None
    return ext.name if ext else by


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _name(host, mac, remote: dict) -> str:
    for value in (
        remote.get("name"),
        remote.get("hostname"),
        host.state.device_names.get(mac),
        remote.get("oui"),
    ):
        if _text(value):
            return _text(value)
    return ""


def blocked_copy(host) -> dict:
    """mac -> annotation, copied under host.lock: the engine thread changes
    state.blocked while the web reads it ("dictionary changed size")."""
    with host.lock:
        return {m: dict(a) for m, a in host.state.blocked.items()}


def active(blocks: dict) -> dict:
    """The blocks in force (not released by hand in UniFi)."""
    return {m: a for m, a in blocks.items() if not a["released"]}


def _row(ext, host, mac, remote: dict, blocks: dict) -> dict:
    state = host.state
    a = blocks.get(mac)
    return {
        "mac": mac,
        "name": _name(host, mac, remote),
        "randomized": is_randomized_mac(mac),
        "by_label": by_label(host, a["by"] if a else None),
        "since": a["since"] if a else None,
        "expires": ext.expires(state, mac),
    }


def remote_list(host):
    """(rows, as of) from the remote cache; ([], None) before a fetch."""
    cache = getattr(host, "remote_blocked", None)
    return cache.get() if cache is not None else ([], None)


def blocked_upstream(host, mac) -> bool:
    """True when UniFi itself holds a block on mac: it is in the remote
    blocked list, or its snapshot row says `blocked`. Cache and snapshot only."""
    if any(r.get("mac") == mac for r in remote_list(host)[0]):
        return True
    snap = getattr(host, "snapshot", None)
    rows = snap.rows() if snap is not None else []
    return any(
        isinstance(r, dict) and r.get("mac") == mac and r.get("blocked") is True
        for r in rows
    )


def joined_rows(ext, host) -> tuple[list[dict], object]:
    """Rows for every MAC UniFi lists as blocked, plus fresh daemon blocks."""
    remote, as_of = remote_list(host)
    blocks = active(blocked_copy(host))
    rows, seen = [], set()
    for r in remote:
        mac = r["mac"]
        if mac not in seen:
            seen.add(mac)
            rows.append(_row(ext, host, mac, r, blocks))
    for mac in blocks:
        if mac not in seen:
            rows.append(_row(ext, host, mac, {}, blocks))
    return rows, as_of


COLUMNS = [
    Column(key, label, "", sort_key)
    for key, label, sort_key in (
        ("name", "Name", lambda r: r["name"].lower() or None),
        ("mac", "MAC", lambda r: r["mac"]),
        ("type", "Type", lambda r: "randomized" if r["randomized"] else "hardware"),
        ("by", "Blocked By", lambda r: r["by_label"].lower()),
        ("since", "Since", lambda r: r["since"]),
        ("expires", "Expires", lambda r: r["expires"]),
    )
]
_BY_KEY = {c.key: c for c in COLUMNS}


def sort_rows(rows: list[dict], view: dict) -> list[dict]:
    """Sort by the saved view; rows without a value go last either way."""
    col = _BY_KEY.get(view.get("sort")) or _BY_KEY["since"]
    view["sort"] = col.key  # what the headers show as sorted
    present = [r for r in rows if col.sort_key(r) is not None]
    missing = [r for r in rows if col.sort_key(r) is None]
    present.sort(key=col.sort_key, reverse=view.get("dir") == "desc")
    return present + missing

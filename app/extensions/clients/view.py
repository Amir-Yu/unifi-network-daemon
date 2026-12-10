"""Clients view model: pure helpers for the Clients tab (no I/O).

Rows are UniFi ``stat/sta`` dicts (plus ``blocked``). Any field may be
None, empty or a non-string, so everything is coerced defensively.
"""

from dataclasses import dataclass, field
from typing import Any, Callable

from app.core.rows import _s, display_name, sort_rows  # noqa: F401 (re-exported)

from ..base import Column
from .groups import match_group


def fmt_bytes(n: int | None) -> str:
    if n is None:
        return ""
    try:
        size = float(n)
    except (TypeError, ValueError):
        return ""
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        size /= 1024
        # Compare the rounded value, so 1048575 B reads "1.0 MB", not "1024.0 KB".
        if round(size, 1) < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
    return ""  # pragma: no cover


def _num(value: Any) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value) if not isinstance(value, (int, float)) else value
    except (TypeError, ValueError):
        return None


def signal_label(dbm: int | None) -> str:
    dbm = _num(dbm)
    if dbm is None:
        return ""
    word = (
        "Strong"
        if dbm >= -60
        else "Good"
        if dbm >= -70
        else "Fair"
        if dbm >= -80
        else "Weak"
    )
    return f"{word} ({dbm:g} dBm)"


def ip_key(ip: str | None) -> tuple:
    """Numeric octets; anything that is not IPv4 sorts after all IPs."""
    parts = _s(ip).split(".")
    if len(parts) == 4 and all(p.isascii() and p.isdigit() for p in parts):
        return (0, *(int(p) for p in parts))
    return (1,)


def _name_key(c: dict) -> str | None:
    return display_name(c)[0].lower() or None


def _traffic(c: dict) -> int | float | None:
    rx, tx = _num(c.get("rx_bytes")), _num(c.get("tx_bytes"))
    if rx is None and tx is None:
        return None
    return (rx or 0) + (tx or 0)


def _text_key(field_name: str) -> Callable[[dict], str | None]:
    return lambda c: _s(c.get(field_name)).lower() or None


def _ip_sort(c: dict) -> tuple | None:
    return ip_key(c.get("ip")) if _s(c.get("ip")) else None


CORE_COLUMNS: dict[str, Column] = {
    key: Column(key, label, f"clients/col_{key}.html", sort_key)
    for key, label, sort_key in (
        ("name", "Name", _name_key),
        ("ip", "IP", _ip_sort),
        ("mac", "MAC", _text_key("mac")),
        ("tags", "Tags", None),
        ("network", "Network", _text_key("network")),
        ("traffic", "Traffic", _traffic),
        ("signal", "Signal", lambda c: _num(c.get("signal"))),
    )
}

_SEARCH_FIELDS = ("name", "hostname", "ip", "mac", "oui")


def search(rows: list[dict], text: str) -> list[dict]:
    needle = _s(text).lower()
    if not needle:
        return list(rows)
    return [
        r for r in rows if any(needle in _s(r.get(f)).lower() for f in _SEARCH_FIELDS)
    ]


@dataclass
class Group:
    name: str
    rows: list[dict] = field(default_factory=list)


def _bucket(rows: list[dict], name_of: Callable[[dict], str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(name_of(r), []).append(r)
    return out


def group_rows(rows: list[dict], mode: str, group_rules: list[dict]) -> list[Group]:
    if mode == "network":
        buckets = _bucket(rows, lambda r: _s(r.get("network")) or "No network")
        names = sorted((n for n in buckets if n != "No network"), key=str.lower)
        names += ["No network"] if "No network" in buckets else []
        return [Group(n, buckets[n]) for n in names]
    if mode == "status":
        buckets = _bucket(rows, lambda r: "Blocked" if r.get("blocked") else "Online")
        return [Group(n, buckets[n]) for n in ("Online", "Blocked") if n in buckets]
    if mode == "group_rules":
        buckets = _bucket(rows, lambda r: match_group(r, group_rules) or "Other")
        names = [r["name"] for r in group_rules if r.get("name") in buckets]
        names += ["Other"] if "Other" in buckets else []
        return [Group(n, buckets[n]) for n in dict.fromkeys(names)]
    return [Group("All", rows)]


def offline_rows(remote: list[dict], online: list[dict]) -> list[dict]:
    """UniFi's blocked rows that are not in the snapshot, as table rows.

    They are offline: `last_ip` stays apart from `ip` so nothing probes or
    links an address the device no longer holds.
    """
    seen = {_s(c.get("mac")).lower() for c in online}
    return [
        {
            **r,
            "blocked": True,
            "offline": True,
            "network": r.get("last_connection_network_name"),
        }
        for r in remote
        if _s(r.get("mac")).lower() not in seen
    ]

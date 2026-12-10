"""Activity tab data: the merged log, filtered then capped (pure, no I/O)."""

from app.core.rows import display_name

LIMIT = 200
MANUAL = "manual"  # filter value: every manual_* verb, whatever its ext


def _device_name(mac: str, row: dict | None, device_names: dict) -> str:
    """The user's name first, then the daemon's, then hostname/vendor."""
    name, named = display_name(row or {})
    if named:
        return name
    return device_names.get(mac) or ("" if name == mac else name)


def _matches_ext(entry: dict, ext: str) -> bool:
    if not ext:
        return True
    if ext == MANUAL:
        return str(entry.get("verb") or "").startswith("manual_")
    return entry.get("ext") == ext


def activity_rows(log, rows, device_names, view, ext_name) -> list[dict]:
    """Newest-first entries (filtered, then the first LIMIT) with a device name."""
    by_mac = {r.get("mac"): r for r in rows if r.get("mac")}
    needle = view["device"].strip().lower()
    out = []
    for entry in reversed(log):
        if not _matches_ext(entry, view["ext"]):
            continue
        mac = str(entry.get("mac") or "").lower()
        name = _device_name(mac, by_mac.get(mac), device_names) if mac else ""
        if needle and needle not in mac and needle not in name.lower():
            continue
        ext_id = entry.get("ext") or ""
        out.append(
            {
                **entry,
                "mac": mac,
                "device": name,
                "ext_label": ext_name(ext_id) or ext_id,
            }
        )
        if len(out) == LIMIT:
            break
    return out

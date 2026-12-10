"""Rewrites older state.json shapes into the current one.

`migrate` is pure and idempotent: State runs it on every load, so a file
written by any earlier version (or by legacy code paths that still run) is
normalised before use.
"""

import copy

# Legacy rule names that are now extensions.
LEGACY_EXT = {"iphone_guard": "iphone-guard"}

# Log `rule` values owned by an extension other than "rules".
_LOG_EXT = {
    "iphone_guard": "iphone-guard",
    "iphone-guard": "iphone-guard",
    "expiry": "blocked",
    "manual": "blocked",
}


def migrate(data: dict) -> dict:
    out = copy.deepcopy(data)
    exts = out.setdefault("extensions", {})
    out.setdefault("ui", {})
    _rule_to_extension(out, exts)
    _named_lists(out, exts)
    _block_ttl(out, exts)
    _present(out)
    _blocked(out)
    out["log"] = [_log_entry(e) for e in out.get("log", [])]
    return out


BACKUP_SUFFIX = ".pre-extensions"


def is_legacy(data: dict) -> bool:
    """True when the file predates the extensions shape.

    Deliberately narrower than "migrate() changes it": renaming old log
    entries or presence keys is harmless to an older image, so it is not a
    reason to back the file up.
    """
    if "extensions" not in data or "named_lists" in data:
        return True
    if isinstance(data.get("blocked"), list):  # pre-annotation block record
        return True
    params, flags = data.get("rule_params", {}), data.get("rule_flags", {})
    return any(r in params or r in flags for r in LEGACY_EXT)


def write_backup_once(path: str, original: bytes) -> None:
    """Keep the pre-migration bytes so an older image can be rolled back to."""
    backup = path + BACKUP_SUFFIX
    try:
        with open(backup, "xb") as f:  # "x": never overwrite an existing one
            f.write(original)
    except FileExistsError:
        pass


def _rule_to_extension(out, exts):
    params = out.setdefault("rule_params", {})
    flags = out.setdefault("rule_flags", {})
    for rule, ext_id in LEGACY_EXT.items():
        if rule in params:
            ext = exts.setdefault(ext_id, {})
            settings = {**params.pop(rule), **ext.get("settings", {})}
            allowed = settings.get("allowed_iphones")
            if isinstance(allowed, list):  # all MACs lowercase everywhere
                settings["allowed_iphones"] = [
                    m.lower() if isinstance(m, str) else m for m in allowed
                ]
            ext["settings"] = settings
        if rule in flags:
            ext = exts.setdefault(ext_id, {})
            on = flags.pop(rule)
            ext.setdefault("enabled", on)


def _named_lists(out, exts):
    legacy = (out.pop("named_lists", None) or {}).get("allowed_iphones")
    if not legacy:
        return
    settings = exts.setdefault("iphone-guard", {}).setdefault("settings", {})
    if not settings.get("allowed_iphones"):
        settings["allowed_iphones"] = [m.lower() for m in legacy]


def _block_ttl(out, exts):
    # The UI-saved expiry moved to the Blocked extension's ttl_days. Popping
    # the old key makes this a one-time move; a ttl_days already there was
    # written later, so it wins.
    ttl = out.get("settings", {}).pop("block_ttl_days", None)
    if ttl is not None:
        blocked = exts.setdefault("blocked", {}).setdefault("settings", {})
        blocked.setdefault("ttl_days", ttl)


def _present(out):
    # A flat list from the old app-level presence feed only ever tracked
    # iphone_guard's devices. Presence is keyed by extension id.
    present = out.get("present")
    if isinstance(present, list):
        present = {"iphone_guard": present}
    if not isinstance(present, dict):
        return
    renamed = {}
    for key, macs in present.items():
        merged = renamed.setdefault(LEGACY_EXT.get(key, key), [])
        merged += [m for m in macs if m not in merged]
    out["present"] = renamed


def _blocked(out):
    """Block record -> {mac: {"since": iso | None, "by", "released"}}.

    Older files hold a MAC list plus a `blocked_at` {mac: iso} map, or a
    {mac: iso} dict. Who blocked those is unknown. A missing `since` stays
    None; State starts its clock at load time.
    """
    raw = out.get("blocked") or {}
    at = out.pop("blocked_at", None) or {}
    at = {str(m).lower(): t for m, t in at.items()} if isinstance(at, dict) else {}
    if isinstance(raw, list):
        raw = {m: at.get(str(m).lower()) for m in raw}
    blocked = {}
    for mac, value in raw.items():
        a = dict(value) if isinstance(value, dict) else {"since": value}
        a.setdefault("since", None)
        a["by"] = a.get("by") or "unknown"
        a["released"] = bool(a.get("released", False))
        blocked[mac.lower()] = a
    out["blocked"] = blocked


def _log_entry(entry):
    entry = dict(entry)
    rule = entry.get("rule")
    if rule in LEGACY_EXT:
        entry["rule"] = LEGACY_EXT[rule]
    entry.setdefault("ext", _LOG_EXT.get(rule, "rules"))
    return entry

"""Matching a client against Clients group rules (shared by extensions)."""

from typing import Any


def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _texts(rule: dict, key: str) -> list[str]:
    values = rule.get(key)
    values = values if isinstance(values, list) else []
    return [t for t in (_s(v).casefold() for v in values) if t]


def match_group(client: dict, rules: list[dict]) -> str | None:
    """Name of the first rule the client matches, else None.

    Matches when the UniFi name or hostname starts with a prefix, or the
    vendor (oui) contains a vendor string, all case-insensitively.
    """
    names = [_s(client.get(k)).casefold() for k in ("name", "hostname")]
    oui = _s(client.get("oui")).casefold()
    for rule in rules:
        if any(n.startswith(p) for p in _texts(rule, "prefixes") for n in names):
            return rule.get("name")
        if oui and any(v in oui for v in _texts(rule, "vendors")):
            return rule.get("name")
    return None

"""Group rules for the Clients tab: matching, prefix suggestions and the
rule-list edits behind the group_add / group_delete / group_move commands.

A rule is {"name", "prefixes", "vendors"}. Pure functions, no I/O.
"""

import re
from typing import Any

from app.core.group_match import _s, _texts, match_group  # noqa: F401 (re-exported)

_TOKEN = re.compile(r"[a-z0-9]+")


def _token(client: dict) -> str:
    """Leading [a-z0-9] run of the UniFi name, else of the hostname."""
    text = _s(client.get("name")) or _s(client.get("hostname"))
    found = _TOKEN.match(text.casefold())
    return found.group(0) if found else ""


def suggest_prefixes(
    clients: list[dict],
    rules: list[dict],
    min_count: int = 2,
    min_len: int = 3,
    limit: int = 8,
) -> list[tuple[str, int]]:
    """Leading strings shared by several ungrouped clients: brands, not models."""
    counts: dict[str, int] = {}
    for c in clients:
        if match_group(c, rules) is not None:
            continue
        token = _token(c)
        for k in range(min_len, len(token) + 1):
            counts[token[:k]] = counts.get(token[:k], 0) + 1
    accepted: list[tuple[str, int]] = []
    for prefix, n in sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0]))):
        if n < min_count:
            continue
        if any(a.startswith(prefix) or prefix.startswith(a) for a, _ in accepted):
            continue
        accepted.append((prefix, n))
    return accepted[:limit]


# --- rule edits (raise ValueError; the route turns that into a 400) ---------


def _list(value: Any, field: str) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{field} must be a list of strings")
    return [v.strip() for v in value if v.strip()]


MAX_RULES = 50
MAX_ITEMS = 20
MAX_LEN = 64
RESERVED = "other"  # the catch-all group's name


def _capped(items: list[str], field: str) -> list[str]:
    if len(items) > MAX_ITEMS:
        raise ValueError(f"at most {MAX_ITEMS} {field}")
    if any(len(i) > MAX_LEN for i in items):
        raise ValueError(f"each of {field} must be at most {MAX_LEN} characters")
    return items


def add_rule(rules: list[dict], payload: dict) -> list[dict]:
    name = _s(payload.get("name"))
    if not name:
        raise ValueError("name is required")
    if len(name) > MAX_LEN:
        raise ValueError(f"name must be at most {MAX_LEN} characters")
    if name.casefold() == RESERVED:
        raise ValueError(f"{name!r} is reserved for ungrouped devices")
    if len(rules) >= MAX_RULES:
        raise ValueError(f"at most {MAX_RULES} groups")
    if any(_s(r.get("name")).casefold() == name.casefold() for r in rules):
        raise ValueError(f"group {name!r} already exists")
    prefixes = _capped(_list(payload.get("prefixes"), "prefixes"), "prefixes")
    vendors = _capped(_list(payload.get("vendors"), "vendors"), "vendors")
    if not prefixes and not vendors:
        raise ValueError("at least one prefix or vendor is required")
    return rules + [{"name": name, "prefixes": prefixes, "vendors": vendors}]


def _index(rules: list[dict], payload: dict) -> int:
    name = _s(payload.get("name"))
    for i, r in enumerate(rules):
        if r.get("name") == name:
            return i
    raise ValueError(f"no group {name!r}")


def delete_rule(rules: list[dict], payload: dict) -> list[dict]:
    i = _index(rules, payload)
    return rules[:i] + rules[i + 1 :]


def move_rule(rules: list[dict], payload: dict) -> list[dict]:
    i = _index(rules, payload)
    to = payload.get("to")
    if isinstance(to, str) and to.strip().lstrip("-").isdigit():
        to = int(to)  # htmx form posts send strings
    if isinstance(to, bool) or not isinstance(to, int):
        raise ValueError("to must be an integer")
    rest = rules[:i] + rules[i + 1 :]
    to = max(0, min(to, len(rest)))
    return rest[:to] + [rules[i]] + rest[to:]

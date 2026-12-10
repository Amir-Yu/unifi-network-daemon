"""Rules view model: table rows, sorting and prefix grouping (no I/O)."""

import hashlib
import re
from dataclasses import dataclass, field

from app.core.rows import display_name, sort_rows

SORTS = ("name", "schedule", "action", "on", "last_fired")
COLUMNS = [
    {"key": "name", "label": "Name", "sort_key": True},
    {"key": "matches", "label": "Matches", "sort_key": None},
    {"key": "schedule", "label": "Schedule", "sort_key": True},
    {"key": "action", "label": "Action", "sort_key": True},
    {"key": "on", "label": "On", "sort_key": True},
    {"key": "last_fired", "label": "Last fired", "sort_key": True},
]
OTHER = "Other"
LOG_LIMIT = 100  # entries shown per rule
# Presence entries mention a rule but are not the rule firing.
_NOT_FIRES = ("connected", "disconnected")
_SEP = re.compile(r"[-_ ]")

_SORT_KEYS = {
    "name": lambda r: r["name"].casefold(),
    "schedule": lambda r: r["window"],  # None (Always) goes last
    "action": lambda r: r["action"].casefold(),
    "on": lambda r: int(r["enabled"]),
    "last_fired": lambda r: r["last_fired"],  # None (Never) goes last
}


@dataclass
class RuleGroup:
    name: str
    rows: list[dict] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.rows)


def prefix_of(name: str) -> str:
    """The text before the first '-', '_' or space ('' if the name starts with one)."""
    return _SEP.split(name, 1)[0]


def fires_by_rule(log: list[dict]) -> dict[str, list[dict]]:
    """Rules-extension log entries per rule name, in one pass. Presence
    entries (connected/disconnected) are dropped here, before any limit."""
    out: dict[str, list[dict]] = {}
    for e in log:
        if e.get("ext") == "rules" and e.get("verb") not in _NOT_FIRES:
            out.setdefault(e.get("rule"), []).append(e)
    return out


def last_fired(fires: list[dict]) -> str | None:
    return max((str(e["ts"]) for e in fires if e.get("ts")), default=None)


def device_label(mac, rows, names) -> str:
    """A device's name from the snapshot, else the saved name, else the MAC."""
    mac = str(mac).strip().lower()
    for row in rows:
        if str(row.get("mac") or "").lower() == mac:
            return display_name(row)[0] or mac
    return names.get(mac) or mac


def match_items(match: dict, rows, names) -> list[tuple[str, str]]:
    """(key, text) pairs: MAC values as device names, the rest verbatim."""
    out = []
    for key, val in (match or {}).items():
        if key == "mac":
            out.append((key, device_label(val, rows, names)))
        else:
            out.append((key, str(val)))
    return out


def schedule_text(window) -> str:
    return f"{window[0]}–{window[1]}" if window else "Always"


def build_row(order, rule, state, rows, fires) -> dict:
    spec = rule.spec()
    when = spec.get("when") or {}
    window = when.get("time_between")
    log = fires.get(rule.name, [])[-LOG_LIMIT:]
    action = spec["do"] + (f" / else {spec['else']}" if spec.get("else") else "")
    return {
        "id": hashlib.sha1(rule.name.encode()).hexdigest()[:10],
        "order": order,
        "name": rule.name,
        "enabled": state.rule_enabled(rule.name),
        "spec": spec,
        "log": log,
        "matches": match_items(spec["match"], rows, state.device_names),
        "window": tuple(window) if window else None,
        "schedule": schedule_text(window),
        "action": action,
        "last_fired": last_fired(fires.get(rule.name, [])),
    }


def sort_name(sort: str) -> str:
    return sort if sort in SORTS else "name"


def sorted_rows(rows: list[dict], sort: str, direction: str) -> list[dict]:
    return sort_rows(rows, _SORT_KEYS[sort_name(sort)], direction == "desc")


def group_by_prefix(rows: list[dict]) -> list[RuleGroup]:
    """Rules sharing a casefolded prefix form a group when there are two or
    more; the rest go in Other (last). Row order is kept within a group."""
    buckets: dict[str, list[dict]] = {}
    for r in rows:
        buckets.setdefault(prefix_of(r["name"]).casefold(), []).append(r)
    groups, other = [], []
    for key, members in buckets.items():
        if key and len(members) >= 2:
            first = min(members, key=lambda r: r["order"])  # rules.yml order
            groups.append(RuleGroup(prefix_of(first["name"]), members))
        else:
            other += members
    groups.sort(key=lambda g: g.name.casefold())
    other_rows = [r for r in rows if any(r is o for o in other)]
    return groups + ([RuleGroup(OTHER, other_rows)] if other_rows else [])

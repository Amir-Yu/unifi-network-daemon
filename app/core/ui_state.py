"""Server-side UI view state (sort, grouping, collapsed groups, tab, pins).

Lives in State.ui so every browser sees the same view. Stored values are
untrusted on read: anything of the wrong type falls back to its default.
"""

import copy
from contextlib import nullcontext

VIEW_DEFAULTS = {
    "clients": {
        "sort": "name",
        "dir": "asc",
        "group_by": "none",
        "filter": "",
        "collapsed": [],
        "columns": None,  # None = all available
        "show_offline": False,
    },
    "rules": {"sort": "name", "dir": "asc", "group_by": "prefix", "collapsed": []},
    "blocked": {"sort": "since", "dir": "desc"},
    "activity": {"ext": "", "device": ""},
}

# Closed sets of allowed values, keyed by (view, setting).
CHOICES = {
    ("clients", "group_by"): {"none", "network", "status", "group_rules"},
    ("rules", "group_by"): {"none", "prefix"},
}

DEFAULT_TAB = "clients"
MAX_TAB_LEN = 64
MAX_PINS = 50
MAX_REF_LEN = 128


def _valid(view, key, value, default) -> bool:
    if (view, key) in CHOICES:
        return value in CHOICES[view, key]
    if key == "dir":
        return value in ("asc", "desc")
    if default is None:  # columns: None or a list of strings
        return value is None or _str_list(value)
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, list):
        return _str_list(value)
    return isinstance(value, str)


def _str_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


class UiState:
    def __init__(self, state, lock=None):
        self._state = state
        self._lock = lock if lock is not None else nullcontext()

    def _read(self) -> dict:
        """state.ui for reading; {} if a corrupted file left a non-dict there."""
        ui = self._state.ui
        return ui if isinstance(ui, dict) else {}

    def _ui(self) -> dict:
        """state.ui for writing, repaired to {} if it is not a dict."""
        if not isinstance(self._state.ui, dict):
            self._state.ui = {}
        return self._state.ui

    def _views(self) -> dict:
        ui = self._ui()
        if not isinstance(ui.get("views"), dict):
            ui["views"] = {}
        return ui["views"]

    def view(self, name: str) -> dict:
        defaults = VIEW_DEFAULTS[name]  # KeyError for an unknown view
        views = self._read().get("views")
        stored = views.get(name) if isinstance(views, dict) else None
        stored = stored if isinstance(stored, dict) else {}
        out = {}
        for key, default in defaults.items():
            value = stored.get(key, default)
            out[key] = copy.deepcopy(
                value if _valid(name, key, value, default) else default
            )
        return out

    def update_view(self, name: str, patch: dict) -> dict:
        defaults = VIEW_DEFAULTS[name]
        clean = {}
        for key, value in patch.items():
            if key not in defaults:
                continue
            if not _valid(name, key, value, defaults[key]):
                raise ValueError(f"bad value for {key!r}")
            clean[key] = copy.deepcopy(value)
        with self._lock:
            views = self._views()
            views[name] = {**self.view(name), **clean}
            self._state.save()
            return self.view(name)

    def active_tab(self) -> str:
        tab = self._read().get("active_tab")
        return tab if isinstance(tab, str) and tab else DEFAULT_TAB

    def set_active_tab(self, tab: str) -> None:
        if not isinstance(tab, str) or not 0 < len(tab) <= MAX_TAB_LEN:
            raise ValueError("tab must be a non-empty string")
        with self._lock:
            self._ui()["active_tab"] = tab
            self._state.save()

    def pins(self) -> list[str]:
        pins = self._read().get("pins")
        return [p for p in pins if isinstance(p, str)] if isinstance(pins, list) else []

    def toggle_pin(self, ref: str) -> bool:
        """True when the ref is now pinned."""
        if not isinstance(ref, str) or not ref:
            raise ValueError("ref must be a non-empty string")
        if len(ref) > MAX_REF_LEN:
            raise ValueError(f"ref must be at most {MAX_REF_LEN} characters")
        with self._lock:
            pins = self.pins()
            pinned = ref not in pins
            if pinned and len(pins) >= MAX_PINS:
                raise ValueError(f"at most {MAX_PINS} pins")
            self._ui()["pins"] = (
                pins + [ref] if pinned else [p for p in pins if p != ref]
            )
            self._state.save()
            return pinned

    def group_rules(self) -> list[dict]:
        rules = self._read().get("group_rules")
        if not isinstance(rules, list):
            return []
        return [copy.deepcopy(r) for r in rules if isinstance(r, dict)]

    def set_group_rules(self, rules: list[dict]) -> None:
        if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
            raise ValueError("rules must be a list of objects")
        with self._lock:
            self._ui()["group_rules"] = copy.deepcopy(rules)
            self._state.save()

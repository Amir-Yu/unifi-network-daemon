import json
import os
from datetime import datetime

from app.state_migrate import is_legacy, migrate, write_backup_once

LOG_CAP = 500


class State:
    def __init__(self, path):
        self.path = path
        data = {}
        self._backup = None  # original bytes, kept for rollback on first save
        if os.path.exists(path):
            with open(path, "rb") as f:
                raw = f.read()
            data = json.loads(raw)
            if is_legacy(data):
                self._backup = raw
        data = migrate(data)
        # Entries saved before timestamps existed have no `since`; start
        # their clock now so expiry treats them as freshly blocked rather
        # than unblocking the whole legacy list on the first tick.
        loaded = datetime.now().replace(microsecond=0)
        # mac -> {"since": datetime, "by": ext id | "manual" | "unknown",
        #         "released": bool}: annotations for blocks the daemon made.
        self.blocked = {
            mac: {**a, "since": datetime.fromisoformat(a["since"])
                  if a.get("since") else loaded}
            for mac, a in data["blocked"].items()
        }
        self.rule_flags = data.get("rule_flags", {})
        self.log = data.get("log", [])
        self.rule_params = data.get("rule_params", {})
        self.present = {  # extension id -> set of watched MACs seen online
            rule: {m.lower() for m in macs}
            for rule, macs in (data.get("present") or {}).items()
        }
        self.device_names = data.get("device_names", {})  # mac -> name
        self.settings = data.get("settings", {})  # app-wide settings
        self.extensions = data["extensions"]  # id -> {enabled, settings}
        self.ui = data["ui"]  # persisted UI view state

    # --- block annotations --------------------------------------------

    def annotation(self, mac):
        a = self.blocked.get(mac.lower())
        return dict(a) if a else None

    def is_blocked(self, mac):
        """Blocked by this daemon and not since unblocked by hand in UniFi."""
        a = self.blocked.get(mac.lower())
        return bool(a) and not a["released"]

    def is_released(self, mac):
        a = self.blocked.get(mac.lower())
        return bool(a) and a["released"]

    def active_blocks(self):
        """mac -> annotation, for blocks still in force (not released)."""
        return {m: a for m, a in self.blocked.items() if not a["released"]}

    def mark_blocked(self, mac, by, at=None):
        self.blocked[mac.lower()] = {
            "since": at or datetime.now().replace(microsecond=0),
            "by": by,
            "released": False,
        }

    def mark_unblocked(self, mac):
        self.blocked.pop(mac.lower(), None)

    def mark_released(self, mac):
        a = self.blocked.get(mac.lower())
        if a:
            a["released"] = True

    def clear_released(self, mac):
        """Forget a released annotation; True if there was one."""
        if not self.is_released(mac):
            return False
        del self.blocked[mac.lower()]
        return True

    def blocked_since(self, mac):
        """When the daemon's block in force began; None if none is."""
        return self.blocked[mac.lower()]["since"] if self.is_blocked(mac) else None

    # --- per-YAML-rule switches -------------------------------------------

    def rule_enabled(self, name):
        return self.rule_flags.get(name, True)

    def set_rule_enabled(self, name, on):
        self.rule_flags[name] = on

    # --- extensions -----------------------------------------------------

    def ext_enabled(self, ext_id, default=True):
        return self.extensions.get(ext_id, {}).get("enabled", default)

    def set_ext_enabled(self, ext_id, on):
        self.extensions.setdefault(ext_id, {})["enabled"] = bool(on)

    def ext_setting(self, ext_id, key, default=None):
        return self._ext_settings(ext_id).get(key, default)

    def set_ext_setting(self, ext_id, key, value):
        ext = self.extensions.setdefault(ext_id, {})
        ext.setdefault("settings", {})[key] = value

    def _ext_settings(self, ext_id):
        return self.extensions.get(ext_id, {}).get("settings", {})

    def presence_for(self, ext_id):
        return self.present.get(ext_id, set())

    def set_presence(self, ext_id, macs):
        self.present[ext_id] = set(macs)

    def add_log(self, entry):
        self.log.append(entry)
        if len(self.log) > LOG_CAP:
            self.log = self.log[-LOG_CAP:]

    def log_for(self, ext_id, rule=None, limit=100):
        """Newest `limit` entries owned by an extension, optionally one rule."""
        entries = [e for e in self.log if e.get("ext") == ext_id
                   and (rule is None or e.get("rule") == rule)]
        return entries[-limit:]

    # --- generic per-YAML-rule params -----------------------------------

    def get_rule_params(self, rule_name):
        return self.rule_params.get(rule_name, {})

    def get_rule_param(self, rule_name, key, default=None):
        return self.get_rule_params(rule_name).get(key, default)

    def set_rule_param(self, rule_name, key, value):
        self.rule_params.setdefault(rule_name, {})[key] = value

    # --- iPhone Guard allowed-list (its extension setting) --------------

    def get_allowed(self):
        return self.ext_setting("iphone-guard", "allowed_iphones", [])

    def set_allowed(self, macs):
        seen = []
        for m in macs:
            ml = m.strip().lower()
            if ml and ml not in seen:
                seen.append(ml)
        self.set_ext_setting("iphone-guard", "allowed_iphones", seen)

    def seed_allowed(self, macs):
        if not self.get_allowed():
            self.set_allowed(macs)

    def save(self):
        data = {
            "blocked": {
                m: {**a, "since": a["since"].isoformat()}
                for m, a in sorted(self.blocked.items())
            },
            "rule_flags": self.rule_flags,
            "log": self.log,
            "rule_params": self.rule_params,
            "present": {r: sorted(m) for r, m in self.present.items()},
            "device_names": self.device_names,
            "settings": self.settings,
            "extensions": self.extensions,
            "ui": self.ui,
        }
        if self._backup is not None:
            write_backup_once(self.path, self._backup)
            self._backup = None
        tmp = self.path + ".tmp"
        # 0600: the file holds every MAC, name and log line
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.path)

import time
from datetime import datetime, timedelta

from app.notifier import Notifier   # noqa: F401  (re-exported for callers)
from app.rules import Context


class Engine:
    def __init__(self, client, extensions, state, notifier, config, dry_run=True):
        self.client = client
        # Callable returning the extensions to run now (registry.enabled), so
        # switching one off takes effect on the next tick.
        self.extensions = extensions
        self.state = state
        self.notifier = notifier
        self.config = config
        self.dry_run = dry_run
        # RemoteBlockedCache, when wired: its last good list reaches the
        # extensions through Context.remote_blocked.
        self.remote_blocked = None

    def _expire(self, mac, message, online):
        """Carry out a Blocked `expire`: unblock, then forget the client.

        After a successful unblock the client is also forgotten on the
        controller, so throwaway MACs don't pile up in its offline list.
        Online clients are not forgotten: UniFi would re-add them at once.
        Returns the log verb and message.
        """
        if not self.client.unblock(mac):
            return "expire_unblock_failed", message   # stays blocked; retry later
        self.state.mark_unblocked(mac)
        if mac in online:
            return "expire_unblock", message + "; online, not forgotten"
        if self.client.forget(mac):
            return "expire_unblock", message + "; client forgotten"
        return "expire_unblock", message + "; forget failed"   # record lingers

    def _owns(self, a):
        """Rules release only blocks the daemon made and still holds: their
        own, or migrated ones whose author is unknown. Never an external
        block, a manual one, or one released by hand in UniFi."""
        if not self.state.is_blocked(a.mac):
            return False
        return self.state.annotation(a.mac)["by"] in (a.ext, "unknown")

    def _ctx(self, fetch_ok=True):
        return Context(now=datetime.now(), state=self.state,
                       config=self.config, dry_run=self.dry_run,
                       fetch_ok=fetch_ok, release_grace=self._grace(),
                       remote_blocked=(self.remote_blocked.get()
                                       if self.remote_blocked else None))

    def _grace(self):
        """2 x CHECK_INTERVAL: time for a fresh block to reach stat/sta."""
        try:
            interval = float(self.config.get("CHECK_INTERVAL", 60))
        except (TypeError, ValueError):
            interval = 60
        return timedelta(seconds=2 * interval)

    def _gather(self, clients, exts, fetch_ok=True):
        ctx = self._ctx(fetch_ok)
        actions = []
        for ext in exts:
            for a in ext.tick(clients, ctx) or []:
                a.ext = ext.id
                a.rule = a.rule or ext.id
                actions.append(a)
        return actions

    def _presence_log(self, clients, fetch_ok, exts):
        """Emit connect/disconnect entries, attributed to the watching extension.

        Each extension declares its own domain via watches(), so presence
        lands in that extension's tab rather than in a global feed.
        """
        if not fetch_ok:
            # A failed fetch looks identical to "nobody is online". Skip the
            # diff entirely rather than report a false mass-disconnect.
            return []

        ctx = self._ctx()
        by_mac = {(c.get("mac") or "").lower(): c for c in clients}
        entries = []

        for ext in exts:
            watched = {m.lower() for m in (ext.watches(ctx) or [])}
            if not watched:
                continue

            online = set()
            for mac in watched & by_mac.keys():
                online.add(mac)
                c = by_mac[mac]
                name = c.get("name") or c.get("hostname")
                if name:
                    # Remember it: an offline device reports no name at all.
                    self.state.device_names[mac] = name

            was = self.state.presence_for(ext.id)
            for mac in sorted(online - was):
                entries.append(self._entry("connected", mac,
                                           f"{self._label(mac)} joined the network",
                                           ext.id, ext.id))
            for mac in sorted(was - online):
                entries.append(self._entry("disconnected", mac,
                                           f"{self._label(mac)} left the network",
                                           ext.id, ext.id))
            self.state.set_presence(ext.id, online)

        return entries

    def _label(self, mac):
        return self.state.device_names.get(mac, mac)

    def _entry(self, verb, mac, message, rule, ext):
        return {"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "verb": verb, "mac": mac, "message": message, "rule": rule,
                "ext": ext}

    def _fetch(self):
        """Prefer the checked fetch; fall back for clients that predate it."""
        checked = getattr(self.client, "get_clients_checked", None)
        if callable(checked):
            result = checked()
            try:
                clients, ok = result
                return clients, ok
            except (TypeError, ValueError):
                pass   # stub/mock without the 2-tuple contract
        return self.client.get_clients(), True

    def tick(self, clients=None, fetch_ok=None):
        """Run enabled extensions. Callers holding a snapshot pass clients +
        fetch_ok; with neither, fetch from the controller."""
        if clients is None:
            if fetch_ok is None:
                clients, fetch_ok = self._fetch()
            else:
                clients = self.client.get_clients()
        elif fetch_ok is None:
            fetch_ok = True
        exts = list(self.extensions())
        actions = self._gather(clients, exts, fetch_ok)
        kicked = set()
        new_log = []

        online = {(c.get("mac") or "").lower() for c in clients}
        blocked_upstream = {(c.get("mac") or "").lower() for c in clients
                            if c.get("blocked") is True}
        for entry in self._presence_log(clients, fetch_ok, exts):
            self.state.add_log(entry)
            new_log.append(entry)

        for a in actions:
            entry = self._entry(a.verb, a.mac, a.message, a.rule, a.ext)

            if a.verb == "report":
                pass   # log-only: reports to app infra, no side effect
            elif a.verb == "notify":
                self.notifier.send(a.message or "")
            elif a.verb == "block":
                # A MAC released by hand in UniFi stays released until the
                # user clears the flag; one UniFi reports blocked is done.
                if (self.state.is_blocked(a.mac) or self.state.is_released(a.mac)
                        or a.mac in blocked_upstream):
                    continue
                if self.dry_run:
                    entry["verb"] = "would_block"
                elif self.client.block(a.mac):
                    self.state.mark_blocked(a.mac, a.ext)
                else:
                    # Console rejected it (e.g. read-only API key). Leave state
                    # untouched so the next tick retries instead of silently
                    # reporting a device as blocked when it is still online.
                    entry["verb"] = "block_failed"
            elif a.verb == "unblock":
                if not self._owns(a):
                    continue
                if self.dry_run:
                    entry["verb"] = "would_unblock"
                elif self.client.unblock(a.mac):
                    self.state.mark_unblocked(a.mac)
                else:
                    entry["verb"] = "unblock_failed"
            elif a.verb == "expire":
                if self.dry_run or not self.state.is_blocked(a.mac):
                    continue
                entry["verb"], entry["message"] = self._expire(
                    a.mac, a.message or "", online)
            elif a.verb == "release":
                if not self.state.is_blocked(a.mac):
                    continue
                self.state.mark_released(a.mac)
                entry["verb"] = "released"
            elif a.verb == "kick":
                if a.mac in kicked:
                    continue
                kicked.add(a.mac)
                if self.dry_run:
                    entry["verb"] = "would_kick"
                elif not self.client.kick(a.mac):
                    entry["verb"] = "kick_failed"
            else:
                continue

            self.state.add_log(entry)
            new_log.append(entry)

        self.state.save()
        return new_log

    def run(self, interval):
        mode = "DRY-RUN" if self.dry_run else "LIVE"
        names = ", ".join(e.name for e in self.extensions()) or "none"
        print(f"Engine starting [{mode}] — extensions: {names}, "
              f"every {interval}s")
        while True:
            self.tick()
            time.sleep(interval)

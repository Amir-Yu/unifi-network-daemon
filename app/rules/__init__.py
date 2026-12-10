import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

_RANDOM_RE = re.compile(r"^.[26ae]:")


@dataclass
class Action:
    verb: str
    mac: str | None = None
    message: str | None = None
    rule: str | None = None  # stamped by the engine with the emitting rule's name
    ext: str | None = None  # id of the emitting extension


@dataclass
class Context:
    now: datetime
    state: "object"
    config: dict = field(default_factory=dict)
    dry_run: bool = False
    # False when this tick's client fetch failed: the rows are then empty,
    # so nothing may be inferred from a device's absence (or presence).
    fetch_ok: bool = True
    # How long a fresh block may take to show up in stat/sta (2 x the check
    # interval) before a row saying "not blocked" is believed.
    release_grace: timedelta = timedelta(seconds=120)
    # UniFi's blocked list as (rows, as_of) from the last successful fetch,
    # as_of None before one; None when no cache is wired.
    remote_blocked: tuple | None = None


def _text(value):
    """Coerce a client field to lowercase text.

    UniFi Network 10.x returns os_name as an int enum and model as None on
    real clients, so these fields cannot be assumed to be strings.
    """
    return "" if value is None else str(value).lower()


def is_randomized_mac(mac):
    return bool(_RANDOM_RE.match(_text(mac)))


# UniFi's own fingerprint IDs, as reported by a 10.x controller. The UI
# renders "Apple iPhone 11" by resolving these against its device database;
# the words never appear on the client object itself.
APPLE_DEV_VENDOR = 320
APPLE_PHONE_DEV_CAT = 44  # handhelds; Macs report 46


def is_iphone(client):
    # A phone using a private Wi-Fi address sends no hostname and has no name
    # until someone renames it by hand, so text matching alone misses exactly
    # the devices this guard exists to catch. Ask the controller instead.
    #
    # But the fingerprint alone over-matches: a live 10.x controller labelled
    # a wired Home Assistant server and two Espressif IoT boards as dev_id 5113
    # ("iPhone"). A real iPhone presents either a private (randomized) address
    # or Apple's own OUI, so require one of those to back the fingerprint.
    if (
        client.get("dev_vendor") == APPLE_DEV_VENDOR
        and client.get("dev_cat") == APPLE_PHONE_DEV_CAT
        and (
            is_randomized_mac(client.get("mac")) or "apple" in _text(client.get("oui"))
        )
    ):
        return True
    # Fall back to text for controllers or clients that report no fingerprint.
    haystack = " ".join(
        _text(client.get(f)) for f in ("model", "os_name", "hostname", "name")
    )
    return "iphone" in haystack or "ios" in haystack.split()


def _parse(hhmm):
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def time_in_window(now, start, end):
    t = now.time()
    s, e = _parse(start), _parse(end)
    if s <= e:
        return s <= t < e
    return t >= s or t < e  # wraps midnight


def client_matches(client, match, ctx):
    mac = _text(client.get("mac"))
    for key, val in match.items():
        if key == "mac":
            if mac != _text(val):
                return False
        elif key == "mac_not_in":
            allowed = {_text(m) for m in ctx.config.get("named_lists", {}).get(val, [])}
            if mac in allowed:
                return False
        elif key == "network":
            if (client.get("network") or "") != val:
                return False
        elif key == "hostname":
            if (client.get("hostname") or "") != val:
                return False
        elif key == "is_iphone":
            if is_iphone(client) != val:
                return False
        elif key == "is_randomized_mac":
            if is_randomized_mac(mac) != val:
                return False
        elif key == "rx_bytes_gt":
            if (client.get("rx_bytes") or 0) <= val:
                return False
        elif key == "tx_bytes_gt":
            if (client.get("tx_bytes") or 0) <= val:
                return False
        elif key == "signal_lt":
            if (client.get("signal") or 0) >= val:
                return False
        else:
            return False  # unknown key never matches
    return True


class Rule:
    name = "base"
    PARAMS = []  # list of {"key","type","label","help"} declared by subclasses

    def evaluate(self, clients, ctx):
        raise NotImplementedError

    def watches(self, ctx):
        """MACs whose connect/disconnect this rule cares about.

        Return an empty collection (the default) to opt out of presence
        tracking entirely. The engine logs join/leave events per rule, so
        each rule's own tab shows only the devices in its domain.
        """
        return []

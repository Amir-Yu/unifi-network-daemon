"""One MAC validator for every command that takes an address from the web."""

import re

_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def normalize_mac(raw) -> str:
    """Lowercase colon-separated MAC; ValueError if it is not one."""
    mac = raw.strip().lower().replace("-", ":") if isinstance(raw, str) else ""
    if not mac:
        raise ValueError("mac is required")
    if not _MAC.match(mac):
        raise ValueError("mac must look like aa:bb:cc:dd:ee:ff")
    return mac

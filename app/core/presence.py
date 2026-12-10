"""Online/offline roster for a set of watched MACs, read from snapshot rows."""


def roster(macs, rows, device_names) -> list[dict]:
    """One entry per watched MAC, in the given order.

    An offline device reports no name, so fall back to the last name the
    engine remembered for it.
    """
    online = {}
    for row in rows:
        mac = (row.get("mac") or "").lower()
        online[mac] = row.get("name") or row.get("hostname") or mac
    return [
        {
            "mac": mac,
            "name": online.get(mac) or device_names.get(mac, mac),
            "online": mac in online,
        }
        for mac in (m.lower() for m in macs)
    ]

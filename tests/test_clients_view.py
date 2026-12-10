from app.extensions.clients.view import (
    CORE_COLUMNS,
    Group,
    display_name,
    fmt_bytes,
    group_rows,
    ip_key,
    search,
    signal_label,
    sort_rows,
)

ODD = [
    {"mac": "aa"},
    {"mac": "bb", "ip": None, "rx_bytes": None, "oui": "", "os_name": 7},
    {"mac": "cc", "ip": "192.168.0.10", "name": "Z"},
    {"mac": "dd", "ip": "192.168.0.9", "hostname": "a"},
]


def macs(rows):
    return [r["mac"] for r in rows]


def test_fmt_bytes_unit_edges():
    assert fmt_bytes(1023) == "1023 B"
    assert fmt_bytes(1024) == "1.0 KB"
    assert fmt_bytes(1048575) == "1.0 MB"
    assert fmt_bytes(1024**4 - 1) == "1.0 TB"
    assert fmt_bytes(1024**5) == "1024.0 TB"
    assert fmt_bytes(10 * 1024**5) == "10240.0 TB"


def test_display_name_non_string_and_blank_names():
    assert display_name({"name": 5, "hostname": "h", "mac": "m"}) == ("5", True)
    assert display_name({"name": "   ", "hostname": "h", "mac": "m"}) == ("h", False)


def test_odd_rows_never_raise():
    for col in (c for c in CORE_COLUMNS.values() if c.sort_key):
        for desc in (False, True):
            sort_rows(ODD, col.sort_key, desc)
    search(ODD, "x")
    group_rows(ODD, "network", [])
    group_rows(ODD, "status", [])
    group_rows(ODD, "group_rules", [])
    display_name({"mac": "m", "name": 5, "hostname": None})
    search([{"mac": "m", "os_name": 7, "name": 5, "ip": 9}], "5")


def test_ip_sorts_numerically_missing_last():
    assert macs(sort_rows(ODD, CORE_COLUMNS["ip"].sort_key, False))[:2] == ["dd", "cc"]
    assert macs(sort_rows(ODD, CORE_COLUMNS["ip"].sort_key, True))[:2] == ["cc", "dd"]
    assert ip_key("1.2.3.4") < ip_key("1.2.3.10") < ip_key(None)
    assert ip_key(None) == ip_key("junk")


def test_display_name_fallback_chain():
    assert display_name({"name": "N", "hostname": "h", "mac": "m"}) == ("N", True)
    assert display_name({"name": "", "hostname": "h", "oui": "o", "mac": "m"}) == (
        "h",
        False,
    )
    assert display_name({"hostname": "", "oui": "o", "mac": "m"}) == ("o", False)
    assert display_name({"mac": "m"}) == ("m", False)


def test_fmt_bytes():
    assert fmt_bytes(None) == ""
    assert fmt_bytes(0) == "0 B"
    assert fmt_bytes(512) == "512 B"
    assert fmt_bytes(1536) == "1.5 KB"
    assert fmt_bytes(9_000_000_000) == "8.4 GB"


def test_signal_label():
    assert signal_label(None) == ""
    assert signal_label(-60) == "Strong (-60 dBm)"
    assert signal_label(-65) == "Good (-65 dBm)"
    assert signal_label(-80) == "Fair (-80 dBm)"
    assert signal_label(-81) == "Weak (-81 dBm)"


def test_search_matches_mac_ip_vendor_case_insensitive():
    rows = [
        {"mac": "aa:bb", "ip": "10.0.0.5", "oui": "Apple Inc", "name": "Phone"},
        {"mac": "cc:dd", "hostname": "Laptop"},
    ]
    assert macs(search(rows, "AA:B")) == ["aa:bb"]
    assert macs(search(rows, "0.0.5")) == ["aa:bb"]
    assert macs(search(rows, "apple")) == ["aa:bb"]
    assert macs(search(rows, "laptop")) == ["cc:dd"]
    assert search(rows, "") == rows


def test_sort_none_last_both_directions_and_stable():
    rows = [
        {"mac": "1", "name": "b"},
        {"mac": "2"},
        {"mac": "3", "name": "a"},
        {"mac": "4", "name": "b"},
        {"mac": "5", "name": ""},
    ]
    key = lambda r: r.get("name")  # noqa: E731
    assert macs(sort_rows(rows, key, False)) == ["3", "1", "4", "2", "5"]
    assert macs(sort_rows(rows, key, True)) == ["1", "4", "3", "2", "5"]


def test_traffic_and_signal_columns():
    t = CORE_COLUMNS["traffic"].sort_key
    assert t({"rx_bytes": 5, "tx_bytes": 7}) == 12
    assert t({}) is None
    assert CORE_COLUMNS["signal"].sort_key({"signal": -50}) == -50
    assert CORE_COLUMNS["name"].template == "clients/col_name.html"


def test_group_rows_modes():
    rows = [
        {"mac": "1", "network": "LAN"},
        {"mac": "2"},
        {"mac": "3", "network": "IoT"},
        {"mac": "4", "network": "LAN", "blocked": True},
    ]
    assert group_rows(rows, "none", []) == [Group("All", rows)]
    assert group_rows(rows, "group_rules", []) == [Group("Other", rows)]
    g = group_rows(rows, "network", [])
    assert [(x.name, macs(x.rows)) for x in g] == [
        ("IoT", ["3"]),
        ("LAN", ["1", "4"]),
        ("No network", ["2"]),
    ]
    s = group_rows(rows, "status", [])
    assert [(x.name, macs(x.rows)) for x in s] == [
        ("Online", ["1", "2", "3"]),
        ("Blocked", ["4"]),
    ]
    assert [
        x.name for x in group_rows([{"mac": "1", "blocked": True}], "status", [])
    ] == ["Blocked"]

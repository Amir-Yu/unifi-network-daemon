from datetime import datetime
from app.rules import (
    is_randomized_mac, is_iphone, time_in_window, client_matches,
)


def test_is_randomized_mac():
    assert is_randomized_mac("a2:11:22:33:44:55") is True   # 2nd nibble 2
    assert is_randomized_mac("a6:11:22:33:44:55") is True
    assert is_randomized_mac("aa:11:22:33:44:55") is True   # nibble a
    assert is_randomized_mac("ae:11:22:33:44:55") is True
    assert is_randomized_mac("00:11:22:33:44:55") is False  # nibble 0
    assert is_randomized_mac("a1:11:22:33:44:55") is False  # nibble 1


def test_is_iphone():
    assert is_iphone({"model": "iPhone", "os_name": ""}) is True
    assert is_iphone({"model": "", "os_name": "iOS 17"}) is True
    assert is_iphone({"model": "Galaxy", "os_name": "Android"}) is False


# The payloads below are verbatim identity fields from a live UniFi 10.x
# controller. An iPhone using a private Wi-Fi address sends no hostname and
# no name, so the only evidence of what it is comes from the fingerprint
# fields the controller resolves against its own device database.
def test_is_iphone_detects_nameless_private_mac_phone():
    assert is_iphone({
        "mac": "72:28:ae:a8:17:02", "os_name": 24, "oui": "",
        "dev_id": 2858, "dev_vendor": 320, "dev_cat": 44,
        "dev_family": 9, "confidence": 2,
    }) is True


def test_is_iphone_still_matches_named_phones():
    assert is_iphone({
        "mac": "ee:f5:70:00:00:01", "name": "iPhone-Alex",
        "dev_id": 5113, "dev_vendor": 320, "dev_cat": 44,
    }) is True


def test_is_iphone_ignores_other_apple_hardware():
    # Same vendor, different category: a Mac laptop must not trip a phone rule.
    assert is_iphone({
        "mac": "9a:77:f9:00:00:02", "name": "PC Laptop Alex",
        "dev_id": 5526, "dev_vendor": 320, "dev_cat": 46,
        "dev_family": 13, "confidence": 93,
    }) is False


def test_is_iphone_ignores_non_apple_randomized_mac():
    # The daemon's own host randomizes its MAC; it is not a phone.
    assert is_iphone({
        "mac": "22:54:6e:00:00:03", "name": "openwrt-box",
        "dev_id": 2664, "dev_vendor": 66, "dev_cat": 1,
    }) is False


def test_is_iphone_survives_absent_fingerprint_fields():
    # Plenty of clients report no fingerprint at all.
    assert is_iphone({"mac": "f0:08:d1:00:00:06",
                      "name": "Zigbee Coordinator"}) is False


def test_time_in_window_wraps_midnight():
    assert time_in_window(datetime(2026, 7, 9, 23, 30), "22:00", "07:00") is True
    assert time_in_window(datetime(2026, 7, 9, 6, 0), "22:00", "07:00") is True
    assert time_in_window(datetime(2026, 7, 9, 12, 0), "22:00", "07:00") is False


def test_time_in_window_same_day():
    assert time_in_window(datetime(2026, 7, 9, 10, 0), "09:00", "17:00") is True
    assert time_in_window(datetime(2026, 7, 9, 20, 0), "09:00", "17:00") is False


def test_client_matches_mac(clients, ctx):
    assert client_matches(clients[0], {"mac": "AA:BB:CC:DD:EE:FF"}, ctx) is True
    assert client_matches(clients[0], {"mac": "00:11:22:33:44:55"}, ctx) is False


def test_client_matches_mac_not_in_named_list(clients, ctx):
    # unknown-phone not in allowed_iphones -> matches
    assert client_matches(clients[1], {"mac_not_in": "allowed_iphones"}, ctx) is True
    # my-iphone IS in allowed_iphones -> does not match
    assert client_matches(clients[2], {"mac_not_in": "allowed_iphones"}, ctx) is False


def test_client_matches_thresholds_and_network(clients, ctx):
    assert client_matches(
        clients[1], {"network": "Guest", "rx_bytes_gt": 5_000_000_000}, ctx
    ) is True
    assert client_matches(clients[0], {"rx_bytes_gt": 5_000_000_000}, ctx) is False
    assert client_matches(clients[1], {"signal_lt": -70}, ctx) is True


def test_client_matches_is_flags(clients, ctx):
    assert client_matches(clients[1], {"is_randomized_mac": True}, ctx) is True
    assert client_matches(clients[2], {"is_iphone": True}, ctx) is True
    assert client_matches(clients[1], {"is_iphone": True}, ctx) is False


def test_client_matches_all_conditions_anded(clients, ctx):
    # network matches but rx does not -> overall False
    assert client_matches(
        clients[0], {"network": "LAN", "rx_bytes_gt": 5_000_000_000}, ctx
    ) is False


# Live misdetections: UniFi fingerprinted these as dev_id 5113 ("iPhone"),
# identical to a real phone, and the guard blocked them. A real iPhone either
# uses a private (randomized) address or Apple's own OUI; these use neither.
def test_is_iphone_rejects_fingerprint_on_burned_in_non_apple_mac():
    for client in (
        {"mac": "00:e2:69:00:00:05", "hostname": "homeassistant.local",
         "name": "HomeAssistant Server", "oui": "",
         "dev_id": 5113, "dev_vendor": 320, "dev_cat": 44, "os_name": 24},
        {"mac": "10:52:1c:00:00:04", "hostname": "shellyswitch25-10521C000004",
         "oui": "Espressif Inc.",
         "dev_id": 5113, "dev_vendor": 320, "dev_cat": 44, "os_name": 24},
        {"mac": "24:62:ab:2d:40:14", "hostname": "MagicHome",
         "oui": "Espressif Inc.",
         "dev_id": 5113, "dev_vendor": 320, "dev_cat": 44, "os_name": 24},
    ):
        assert is_iphone(client) is False, client["mac"]


def test_is_iphone_accepts_fingerprint_on_apple_oui():
    # Private Wi-Fi address turned off: real Apple hardware address.
    assert is_iphone({
        "mac": "4c:e6:c0:11:22:33", "oui": "Apple, Inc.",
        "dev_id": 5113, "dev_vendor": 320, "dev_cat": 44,
    }) is True

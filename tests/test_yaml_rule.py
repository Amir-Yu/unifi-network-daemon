from datetime import datetime
from app.rules.yaml_rule import YamlRule
from app.rules import Context
from app.state import State


def make_ctx(hour, tmp_path):
    return Context(
        now=datetime(2026, 7, 9, hour, 0),
        state=State(str(tmp_path / "s.json")),
        config={"named_lists": {"allowed_iphones": ["00:11:22:33:44:55"]}},
    )


CLIENTS = [
    {"mac": "aa:bb:cc:dd:ee:ff", "network": "LAN", "model": "iPad"},
    {"mac": "00:11:22:33:44:55", "network": "LAN", "model": "iPhone"},
]


def test_curfew_blocks_inside_window(tmp_path):
    rule = YamlRule({
        "name": "curfew",
        "match": {"mac": "aa:bb:cc:dd:ee:ff"},
        "when": {"time_between": ["22:00", "07:00"]},
        "do": "block",
        "else": "unblock",
    })
    actions = rule.evaluate(CLIENTS, make_ctx(23, tmp_path))
    assert [(a.verb, a.mac) for a in actions] == [("block", "aa:bb:cc:dd:ee:ff")]


def test_curfew_unblocks_outside_window(tmp_path):
    rule = YamlRule({
        "name": "curfew",
        "match": {"mac": "aa:bb:cc:dd:ee:ff"},
        "when": {"time_between": ["22:00", "07:00"]},
        "do": "block",
        "else": "unblock",
    })
    actions = rule.evaluate(CLIENTS, make_ctx(12, tmp_path))
    assert [(a.verb, a.mac) for a in actions] == [("unblock", "aa:bb:cc:dd:ee:ff")]


def test_no_when_always_fires(tmp_path):
    rule = YamlRule({
        "name": "quarantine",
        "match": {"mac_not_in": "allowed_iphones"},
        "do": "block",
        "notify": True,
    })
    actions = rule.evaluate(CLIENTS, make_ctx(12, tmp_path))
    verbs = [(a.verb, a.mac) for a in actions]
    assert ("block", "aa:bb:cc:dd:ee:ff") in verbs
    assert ("notify", "aa:bb:cc:dd:ee:ff") in verbs
    assert ("block", "00:11:22:33:44:55") not in verbs  # whitelisted

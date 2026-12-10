import threading
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from app.core.host import Host
from app.extensions.base import UnknownCommand
from app.extensions.rules import RulesExtension, make
from app.rules import Context
from app.rules.yaml_rule import YamlRule
from app.state import State

KIDS = {"name": "kids", "match": {"mac": "aa:bb:cc:dd:ee:ff"}, "do": "block"}
GUEST = {"name": "guest", "match": {"network": "Guest"}, "do": "kick"}
CLIENTS = [
    {"mac": "aa:bb:cc:dd:ee:ff", "network": "LAN"},
    {"mac": "11:22:33:44:55:66", "network": "Guest"},
]


def ext_with(*specs):
    return RulesExtension([YamlRule(s) for s in specs])


def ctx(tmp_path):
    return Context(
        now=datetime(2026, 7, 9, 12, 0), state=State(str(tmp_path / "s.json"))
    )


def host(tmp_path):
    return Host(
        client=MagicMock(),
        state=State(str(tmp_path / "s.json")),
        snapshot=MagicMock(),
        lock=threading.Lock(),
    )


def test_make_loads_yaml_rules_from_rules_path(tmp_path):
    p = tmp_path / "rules.yml"
    p.write_text("rules:\n  - name: r1\n    match: {mac: 'aa'}\n    do: block\n")
    ext = make({"rules_path": str(p)})
    assert (ext.id, ext.name, ext.order) == ("rules", "Rules", 30)
    assert [r.name for r in ext.yaml_rules] == ["r1"]


def test_make_with_missing_file_has_no_rules(tmp_path):
    assert make({"rules_path": str(tmp_path / "none.yml")}).yaml_rules == []


def test_tick_runs_each_rule_and_names_it(tmp_path):
    actions = ext_with(KIDS, GUEST).tick(CLIENTS, ctx(tmp_path))
    assert [(a.rule, a.verb, a.mac) for a in actions] == [
        ("kids", "block", "aa:bb:cc:dd:ee:ff"),
        ("guest", "kick", "11:22:33:44:55:66"),
    ]


def test_rules_ext_respects_per_rule_flag(tmp_path):
    c = ctx(tmp_path)
    c.state.set_rule_enabled("kids", False)
    assert ext_with(KIDS).tick(CLIENTS, c) == []
    assert [a.rule for a in ext_with(KIDS, GUEST).tick(CLIENTS, c)] == ["guest"]


def test_toggle_command_sets_flag_and_saves(tmp_path):
    h = host(tmp_path)
    ext = ext_with(KIDS)
    assert ext.handle(h, "toggle", {"name": "kids", "enabled": False}) == {
        "name": "kids",
        "enabled": False,
    }
    assert State(h.state.path).rule_enabled("kids") is False
    ext.handle(h, "toggle", {"name": "kids", "enabled": "true"})
    assert h.state.rule_enabled("kids") is True


def test_toggle_changes_state_under_the_lock(tmp_path):
    h = host(tmp_path)
    held = []
    real = h.state.set_rule_enabled
    h.state.set_rule_enabled = lambda *a: held.append(h.lock.locked()) or real(*a)
    ext_with(KIDS).handle(h, "toggle", {"name": "kids", "enabled": False})
    assert held == [True] and not h.lock.locked()


def test_toggle_rejects_unknown_rule_and_bad_flag(tmp_path):
    h = host(tmp_path)
    ext = ext_with(KIDS)
    with pytest.raises(ValueError):
        ext.handle(h, "toggle", {"name": "nope", "enabled": True})
    with pytest.raises(ValueError):
        ext.handle(h, "toggle", {"name": "kids", "enabled": "maybe"})
    with pytest.raises(UnknownCommand):
        ext.handle(h, "explode", {})


def test_status_line_counts_rules():
    assert ext_with(KIDS, GUEST).status_line(None) == "2 rules"


def test_tab_context_lists_rules_with_spec_and_log(tmp_path):
    h = host(tmp_path)
    h.state.set_rule_enabled("guest", False)
    h.state.add_log({"ext": "rules", "rule": "kids", "verb": "block"})
    h.state.add_log({"ext": "iphone-guard", "rule": "kids", "verb": "x"})
    rows = {r["name"]: r for r in ext_with(KIDS, GUEST).tab_context(h, {})["rules"]}
    assert rows["kids"]["enabled"] is True
    assert rows["guest"]["enabled"] is False
    assert rows["kids"]["spec"]["do"] == "block"
    assert [e["verb"] for e in rows["kids"]["log"]] == ["block"]


def test_tab_template_renders(tmp_path):
    from pathlib import Path
    from tests.web_host import render_tab
    import app.extensions.rules as pkg

    h = host(tmp_path)
    ext = ext_with(KIDS, {**GUEST, "when": {"time_between": ["22:00", "07:00"]}})
    ext.template_dir = Path(pkg.__file__).parent / "templates"
    html = render_tab(ext, h)
    assert "kids" in html and "22:00" in html

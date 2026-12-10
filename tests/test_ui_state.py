import threading

import pytest

from app.core.ui_state import VIEW_DEFAULTS, UiState
from app.state import State


def make(tmp_path):
    return State(str(tmp_path / "s.json"))


def test_view_defaults_when_missing(tmp_path):
    assert UiState(make(tmp_path)).view("clients") == VIEW_DEFAULTS["clients"]


def test_view_returns_copy(tmp_path):
    ui = UiState(make(tmp_path))
    ui.view("clients")["collapsed"].append("x")
    assert ui.view("clients")["collapsed"] == []


def test_unknown_view(tmp_path):
    with pytest.raises(KeyError):
        UiState(make(tmp_path)).view("nope")


@pytest.mark.parametrize("ui", [None, [], "x", 5, {"views": []}, {"views": "x"}])
def test_corrupt_ui_or_views_repaired_to_defaults(tmp_path, ui):
    st = make(tmp_path)
    st.ui = ui
    state = UiState(st)
    assert state.view("clients") == VIEW_DEFAULTS["clients"]
    assert state.update_view("clients", {"sort": "ip"})["sort"] == "ip"
    assert UiState(State(st.path)).view("clients")["sort"] == "ip"


def test_view_repairs_corrupt_values(tmp_path):
    st = make(tmp_path)
    st.ui = {"views": {"clients": {"dir": "sideways", "collapsed": "x", "sort": 5}}}
    v = UiState(st).view("clients")
    assert v["dir"] == "asc" and v["collapsed"] == [] and v["sort"] == "name"


def test_update_view_persists_across_reload(tmp_path):
    st = make(tmp_path)
    out = UiState(st).update_view(
        "clients",
        {
            "sort": "ip",
            "dir": "desc",
            "collapsed": ["a"],
            "columns": ["ip"],
            "show_offline": True,
        },
    )
    assert out["sort"] == "ip"
    v = UiState(State(st.path)).view("clients")
    assert v["sort"] == "ip" and v["dir"] == "desc" and v["collapsed"] == ["a"]
    assert v["columns"] == ["ip"] and v["show_offline"] is True


def test_update_view_ignores_unknown_keys_and_rejects_bad_types(tmp_path):
    ui = UiState(make(tmp_path))
    ui.update_view("clients", {"bogus": 1, "sort": "ip"})
    assert "bogus" not in ui.view("clients")
    with pytest.raises(ValueError):
        ui.update_view("clients", {"sort": 5})
    with pytest.raises(ValueError):
        ui.update_view("clients", {"collapsed": "x"})
    with pytest.raises(ValueError):
        ui.update_view("clients", {"dir": "sideways"})
    with pytest.raises(ValueError):
        ui.update_view("clients", {"show_offline": "yes"})
    assert ui.view("clients")["sort"] == "ip"
    with pytest.raises(KeyError):
        ui.update_view("nope", {})


def test_bad_patch_changes_nothing(tmp_path):
    ui = UiState(make(tmp_path))
    with pytest.raises(ValueError):
        ui.update_view("clients", {"sort": "ip", "dir": "x"})
    assert ui.view("clients")["sort"] == "name"


def test_active_tab(tmp_path):
    st = make(tmp_path)
    ui = UiState(st)
    assert ui.active_tab() == "clients"
    ui.set_active_tab("settings")
    assert UiState(State(st.path)).active_tab() == "settings"
    for bad in ("", "x" * 100, 5):
        with pytest.raises(ValueError):
            ui.set_active_tab(bad)


def test_toggle_pin(tmp_path):
    st = make(tmp_path)
    ui = UiState(st)
    assert ui.toggle_pin("rule:a") is True
    assert ui.pins() == ["rule:a"]
    assert UiState(State(st.path)).pins() == ["rule:a"]
    assert ui.toggle_pin("rule:a") is False
    assert ui.pins() == []


def test_group_rules(tmp_path):
    st = make(tmp_path)
    UiState(st).set_group_rules([{"name": "Kids", "match": "kid"}])
    assert UiState(State(st.path)).group_rules() == [{"name": "Kids", "match": "kid"}]
    with pytest.raises(ValueError):
        UiState(st).set_group_rules("x")


def test_saves_under_the_lock(tmp_path):
    st = make(tmp_path)
    lock = threading.Lock()
    seen = []
    st.save = lambda: seen.append(lock.locked())
    UiState(st, lock).toggle_pin("a")
    assert seen == [True]

from app.state import State


def test_params_default_empty(tmp_path):
    s = State(str(tmp_path / "s.json"))
    assert s.get_rule_params("kids") == {}
    assert s.get_rule_param("kids", "macs", []) == []


def test_set_and_get_rule_param(tmp_path):
    s = State(str(tmp_path / "s.json"))
    s.set_rule_param("kids", "macs", ["aa:bb"])
    assert s.get_rule_param("kids", "macs") == ["aa:bb"]
    assert s.get_rule_params("kids") == {"macs": ["aa:bb"]}


def test_params_scoped_by_rule(tmp_path):
    s = State(str(tmp_path / "s.json"))
    s.set_rule_param("rule_a", "x", 1)
    s.set_rule_param("rule_b", "x", 2)
    assert s.get_rule_param("rule_a", "x") == 1
    assert s.get_rule_param("rule_b", "x") == 2


def test_params_persist(tmp_path):
    p = str(tmp_path / "s.json")
    s = State(p)
    s.set_rule_param("kids", "macs", ["aa:bb"])
    s.save()
    assert State(p).get_rule_param("kids", "macs") == ["aa:bb"]


def test_allowed_helpers_use_iphone_guard_extension_setting(tmp_path):
    # get_allowed/set_allowed read and write the iPhone Guard extension's
    # setting, not a rule param.
    s = State(str(tmp_path / "s.json"))
    s.set_allowed(["AA:BB"])
    assert s.ext_setting("iphone-guard", "allowed_iphones") == ["aa:bb"]
    assert s.get_allowed() == ["aa:bb"]
    assert s.rule_params == {}

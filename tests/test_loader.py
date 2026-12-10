from app.rules.loader import load_yaml_rules


def test_load_yaml_rules(tmp_path):
    p = tmp_path / "rules.yml"
    p.write_text(
        "rules:\n"
        "  - name: r1\n"
        "    match: {mac: 'aa:bb'}\n"
        "    do: block\n"
    )
    rules = load_yaml_rules(str(p))
    assert len(rules) == 1
    assert rules[0].name == "r1"
    assert rules[0].do == "block"


def test_load_yaml_missing_file_returns_empty(tmp_path):
    assert load_yaml_rules(str(tmp_path / "nope.yml")) == []


def test_code_rule_loading_is_gone():
    """iPhone Guard is an extension now; app.rules.code no longer exists."""
    import importlib.util
    import app.rules.loader as loader
    assert not hasattr(loader, "load_code_rules")
    assert importlib.util.find_spec("app.rules.code") is None

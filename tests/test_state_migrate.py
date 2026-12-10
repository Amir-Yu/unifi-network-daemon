import copy
import json

from app.state import State
from app.state_migrate import migrate


def _legacy():
    return {
        "rule_params": {"iphone_guard": {"allowed_iphones": ["aa"]}},
        "rule_flags": {"iphone_guard": False, "kids": True},
        "settings": {"block_ttl_days": 3},
        "log": [
            {"rule": "iphone_guard"},
            {"rule": "expiry"},
            {"rule": "manual"},
            {"rule": "kids"},
        ],
    }


def test_migrate_moves_iphone_guard_params_and_flag():
    data = _legacy()
    out = migrate(data)
    assert out["extensions"]["iphone-guard"] == {
        "enabled": False,
        "settings": {"allowed_iphones": ["aa"]},
    }
    assert out["extensions"]["blocked"]["settings"]["ttl_days"] == 3
    assert out["rule_flags"] == {"kids": True}
    assert [e["ext"] for e in out["log"]] == [
        "iphone-guard",
        "blocked",
        "blocked",
        "rules",
    ]
    assert out["log"][0]["rule"] == "iphone-guard"


def test_migrate_is_pure():
    data = _legacy()
    before = copy.deepcopy(data)
    migrate(data)
    assert data == before


def test_migrate_is_idempotent():
    d = _legacy()
    d["named_lists"] = {"allowed_iphones": ["BB"]}
    d["present"] = ["AA:01"]
    once = migrate(d)
    assert migrate(once) == once
    assert migrate(migrate({})) == migrate({})


def test_migrate_named_lists_only_fills_empty_allowed():
    out = migrate({"named_lists": {"allowed_iphones": ["BB:CC"]}})
    assert out["extensions"]["iphone-guard"]["settings"]["allowed_iphones"] == ["bb:cc"]
    assert "named_lists" not in out
    out = migrate(_legacy() | {"named_lists": {"allowed_iphones": ["BB"]}})
    assert out["extensions"]["iphone-guard"]["settings"]["allowed_iphones"] == ["aa"]


def test_migrate_moves_legacy_block_ttl_once():
    out = migrate({"settings": {"block_ttl_days": 5, "other": 1}})
    assert out["settings"] == {"other": 1}
    assert out["extensions"]["blocked"]["settings"]["ttl_days"] == 5
    assert migrate(out) == out
    # Both present (written while the two were mirrored): the extension wins.
    out = migrate(
        {
            "settings": {"block_ttl_days": 5},
            "extensions": {"blocked": {"settings": {"ttl_days": 3}}},
        }
    )
    assert "block_ttl_days" not in out["settings"]
    assert out["extensions"]["blocked"]["settings"]["ttl_days"] == 3


def test_state_roundtrip_keeps_extensions_and_ui(tmp_path):
    p = str(tmp_path / "s.json")
    s = State(p)
    s.set_ext_enabled("web-ports", False)
    s.set_ext_setting("web-ports", "ports", [80])
    s.ui["active_tab"] = "rules"
    s.ui["pins"] = ["rules/kids"]
    s.save()
    s2 = State(p)
    assert s2.ext_enabled("web-ports") is False
    assert s2.ext_enabled("other") is True
    assert s2.ext_enabled("other", default=False) is False
    assert s2.ext_setting("web-ports", "ports") == [80]
    assert s2.ext_setting("web-ports", "nope", 9) == 9
    assert s2.ui == {"active_tab": "rules", "pins": ["rules/kids"]}


def test_get_allowed_reads_extension_setting(tmp_path):
    s = State(str(tmp_path / "s.json"))
    s.set_ext_setting("iphone-guard", "allowed_iphones", ["aa:bb"])
    assert s.get_allowed() == ["aa:bb"]
    s.set_allowed(["CC:DD"])
    assert s.ext_setting("iphone-guard", "allowed_iphones") == ["cc:dd"]


def test_state_loads_legacy_file_through_migration(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(_legacy()))
    s = State(str(p))
    assert s.ext_enabled("iphone-guard") is False
    assert s.get_allowed() == ["aa"]
    assert s.ext_setting("blocked", "ttl_days") == 3
    assert "block_ttl_days" not in s.settings
    assert s.log[0]["ext"] == "iphone-guard"
    s.save()
    saved = json.loads(p.read_text())
    assert "iphone_guard" not in saved["rule_params"]
    assert saved["extensions"]["iphone-guard"]["enabled"] is False


def test_legacy_file_backed_up_on_first_save(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(_legacy(), indent=1))
    original = p.read_bytes()
    State(str(p)).save()
    backup = tmp_path / "s.json.pre-extensions"
    assert backup.read_bytes() == original
    s = State(str(p))
    s.set_allowed(["zz"])
    s.save()
    assert backup.read_bytes() == original


def test_existing_backup_never_overwritten(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(_legacy()))
    backup = tmp_path / "s.json.pre-extensions"
    backup.write_bytes(b"older")
    State(str(p)).save()
    assert backup.read_bytes() == b"older"


def test_migrated_file_writes_no_backup(tmp_path):
    p = tmp_path / "s.json"
    State(str(p)).save()  # fresh state: already the new shape
    s = State(str(p))
    s.add_log({"rule": "iphone_guard"})  # an old entry name; shape still new
    s.save()
    State(str(p)).save()
    assert not (tmp_path / "s.json.pre-extensions").exists()


def test_migrate_renames_presence_key():
    assert migrate({"present": ["AA:01"]})["present"] == {"iphone-guard": ["AA:01"]}
    out = migrate({"present": {"iphone_guard": ["aa:01"], "iphone-guard": ["aa:02"],
                               "other": ["aa:03"]}})
    assert out["present"] == {"iphone-guard": ["aa:01", "aa:02"], "other": ["aa:03"]}


def test_rule_names_are_no_longer_aliased_to_iphone_guard(tmp_path):
    """The legacy State aliases are gone: rule flags/params are YAML-only."""
    s = State(str(tmp_path / "s.json"))
    s.set_ext_enabled("iphone-guard", False)
    assert s.rule_enabled("iphone_guard") is True
    s.set_ext_setting("iphone-guard", "allowed_iphones", ["aa"])
    assert s.get_rule_params("iphone_guard") == {}

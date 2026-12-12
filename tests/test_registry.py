from pathlib import Path

import pytest

from app.extensions.base import Extension
from app.extensions.registry import Registry
from app.state import State


class CoreFake(Extension):
    id = "core-fake"
    name = "Core Fake"
    core = True


class PlainFake(Extension):
    id = "plain-fake"
    name = "Plain Fake"


def _state(tmp_path):
    return State(str(tmp_path / "s.json"))


def test_registry_core_always_enabled_and_locked(tmp_path):
    reg = Registry([CoreFake(), PlainFake()], State(str(tmp_path / "s.json")))
    reg.state.set_ext_enabled("core-fake", False)
    assert reg.is_enabled("core-fake")
    pytest.raises(ValueError, reg.set_enabled, "core-fake", False)


def test_registry_unknown_id(tmp_path):
    reg = Registry([PlainFake()], _state(tmp_path))
    assert reg.get("nope") is None
    assert reg.is_enabled("nope") is False
    pytest.raises(ValueError, reg.set_enabled, "nope", True)


def test_registry_disabled_extension_not_in_enabled(tmp_path):
    reg = Registry([CoreFake(), PlainFake()], _state(tmp_path))
    assert [e.id for e in reg.enabled()] == ["core-fake", "plain-fake"]
    reg.set_enabled("plain-fake", False)
    assert reg.state.ext_enabled("plain-fake") is False
    assert [e.id for e in reg.enabled()] == ["core-fake"]
    assert reg.get("plain-fake") is not None  # still registered


def test_registry_orders_by_order_then_name(tmp_path):
    class B(Extension):
        id, name, order = "b", "Beta", 10

    class A(Extension):
        id, name, order = "a", "Alpha", 10

    class First(Extension):
        id, name, order = "z", "Zulu", 1

    reg = Registry([B(), A(), First()], _state(tmp_path))
    assert [e.id for e in reg.all()] == ["z", "a", "b"]


def test_discover_loads_make_and_sets_template_dir(tmp_path):
    deps = {"marker": object()}
    reg = Registry.discover(_state(tmp_path), deps, package="tests.fake_exts")
    assert [e.id for e in reg.all()] == ["alpha"]  # _hidden skipped
    alpha = reg.get("alpha")
    assert alpha.deps is deps
    expected = Path(__file__).parent / "fake_exts" / "alpha" / "templates"
    assert alpha.template_dir == expected
    assert (alpha.template_dir / "alpha.html").exists()


def test_discover_finds_built_in_extensions_in_order(tmp_path):
    deps = {"rules_path": str(tmp_path / "none.yml"), "block_ttl_days": 7}
    reg = Registry.discover(_state(tmp_path), deps)
    assert [(e.id, e.order) for e in reg.all()] == [
        ("clients", 10),
        ("blocked", 20),
        ("rules", 30),
        ("iphone-guard", 40),
        ("web-ports", 50),
        ("controller-health", 60),
        ("uptime-kuma", 65),
        ("self-hosted", 70),
    ]
    for ext in reg.all():
        if ext.tab_template is None:  # column-only extensions have no tab
            continue
        prefix, file = ext.tab_template.split("/")
        assert prefix == ext.id
        assert (ext.template_dir / file).exists()

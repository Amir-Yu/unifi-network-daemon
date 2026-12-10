import math

import pytest

from app.extensions.base import Extension, Field, UnknownCommand
from app.state import State


def test_field_mac_list_coerces():
    f = Field("m", "mac_list", "M")
    assert f.coerce(" AA:BB:CC:DD:EE:01 , cc:dd:ee:ff:00:02,aa:bb:cc:dd:ee:01,") == [
        "aa:bb:cc:dd:ee:01", "cc:dd:ee:ff:00:02"]
    assert f.coerce(["AA:BB:CC:DD:EE:01", "", " cc:dd:ee:ff:00:02 "]) == [
        "aa:bb:cc:dd:ee:01", "cc:dd:ee:ff:00:02"]
    assert f.coerce(
        "aa:bb:cc:dd:ee:01\r\ncc:dd:ee:ff:00:02\n\naa:bb:cc:dd:ee:01"
    ) == ["aa:bb:cc:dd:ee:01", "cc:dd:ee:ff:00:02"]
    pytest.raises(ValueError, f.coerce, "not-a-mac")  # one per line
    pytest.raises(ValueError, f.coerce, 5)


def test_field_number_rejects_below_min_and_nan():
    f = Field("t", "number", "T", min=0)
    assert f.coerce("7") == 7 and f.coerce("1.5") == 1.5
    assert isinstance(f.coerce("7"), int)
    for bad in ("-1", "nan", "x", None, math.inf):
        pytest.raises(ValueError, f.coerce, bad)


def test_field_bool_and_text():
    b = Field("b", "bool", "B")
    assert b.coerce(True) is True and b.coerce("false") is False
    assert b.coerce(" TRUE ") is True
    pytest.raises(ValueError, b.coerce, "yes")
    assert Field("x", "text", "X").coerce("  hi ") == "hi"


class Guard(Extension):
    id = "guard"
    name = "Guard"
    settings = [Field("ttl", "number", "TTL", default=7)]


def test_setting_falls_back_to_field_default(tmp_path):
    st = State(str(tmp_path / "s.json"))
    ext = Guard()
    assert ext.setting(st, "ttl") == 7
    assert ext.setting(st, "missing") is None
    st.set_ext_setting("guard", "ttl", 3)
    assert ext.setting(st, "ttl") == 3


def test_setting_default_is_a_copy(tmp_path):
    class Lists(Extension):
        id, name = "lists", "Lists"
        settings = [Field("macs", "mac_list", "M", default=[])]

    st = State(str(tmp_path / "s.json"))
    Lists().setting(st, "macs").append("aa")
    assert Lists().setting(st, "macs") == []
    assert Lists.settings[0].default == []


def test_extension_defaults_contribute_nothing():
    ext = Guard()
    assert ext.tab_context(None, {}) == {}
    assert ext.client_columns(None) == []
    assert ext.row_actions(None, {}) == []
    assert ext.badges(None, {}) == []
    assert ext.annotate(None, {}) == {}
    assert ext.tick([], None) == []
    assert ext.watches(None) == []
    assert ext.status_line(None) == ""
    assert ext.tab_template is None and ext.template_dir is None
    pytest.raises(UnknownCommand, ext.handle, None, "nope", {})


def test_field_lookup_by_key():
    class E(Extension):
        id = "e"
        name = "E"
        settings = [Field("a", "text", "A"), Field("b", "number", "B")]

    assert E().field("b").label == "B"
    assert E().field("nope") is None

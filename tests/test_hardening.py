import os
import stat

import pytest

from app.core.macs import normalize_mac
from app.core.ui_state import MAX_PINS, UiState
from app.state import State
from app.unifi_client import parse_verify


@pytest.mark.parametrize("raw", [None, "", "aa:bb", "<script>", "zz:zz:zz:zz:zz:zz", 5, "a" * 5000])
def test_normalize_mac_rejects_junk(raw):
    with pytest.raises(ValueError):
        normalize_mac(raw)


def test_normalize_mac_canonicalises():
    assert normalize_mac(" AA-BB-CC-DD-EE-FF ") == "aa:bb:cc:dd:ee:ff"


def test_parse_verify():
    assert parse_verify(None) is False
    assert parse_verify("false") is False
    assert parse_verify("TRUE") is True
    assert parse_verify("/certs/unifi.pem") == "/certs/unifi.pem"


def test_state_file_is_owner_only(tmp_path):
    st = State(str(tmp_path / "s.json"))
    st.save()
    assert stat.S_IMODE(os.stat(st.path).st_mode) == 0o600


def test_pins_are_capped(tmp_path):
    ui = UiState(State(str(tmp_path / "s.json")))
    for i in range(MAX_PINS):
        ui.toggle_pin(f"rules/r{i}")
    with pytest.raises(ValueError):
        ui.toggle_pin("rules/one-too-many")
    with pytest.raises(ValueError):
        ui.toggle_pin("x" * 500)


def test_startup_log_points_to_the_password_but_never_prints_it(capsys, monkeypatch):
    from app.web.auth import announce_login

    monkeypatch.setenv("UI_PASSWORD", "pw-123456789012")
    announce_login()
    out = capsys.readouterr().out
    assert "UI_PASSWORD" in out and "pw-123456789012" not in out

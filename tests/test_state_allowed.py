from app.state import State


def test_allowed_defaults_empty(tmp_path):
    s = State(str(tmp_path / "s.json"))
    assert s.get_allowed() == []


def test_set_and_get_allowed_lowercases_and_dedups(tmp_path):
    s = State(str(tmp_path / "s.json"))
    s.set_allowed(["AA:BB", "aa:bb", "CC:DD"])
    assert s.get_allowed() == ["aa:bb", "cc:dd"]


def test_seed_only_sets_when_empty(tmp_path):
    s = State(str(tmp_path / "s.json"))
    s.seed_allowed(["aa:bb"])
    assert s.get_allowed() == ["aa:bb"]
    s.seed_allowed(["cc:dd"])            # already populated -> ignored
    assert s.get_allowed() == ["aa:bb"]


def test_allowed_persists(tmp_path):
    p = str(tmp_path / "s.json")
    s = State(p)
    s.set_allowed(["aa:bb"])
    s.save()
    assert State(p).get_allowed() == ["aa:bb"]

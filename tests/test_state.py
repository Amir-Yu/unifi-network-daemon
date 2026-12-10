from app.state import State


def test_blocked_roundtrip(tmp_path):
    p = str(tmp_path / "state.json")
    s = State(p)
    assert s.is_blocked("aa:bb") is False
    s.mark_blocked("AA:BB", "manual")
    assert s.is_blocked("aa:bb") is True
    s.mark_unblocked("aa:bb")
    assert s.is_blocked("aa:bb") is False


def test_persists_and_reloads(tmp_path):
    p = str(tmp_path / "state.json")
    s = State(p)
    s.mark_blocked("aa:bb", "manual")
    s.set_rule_enabled("curfew", False)
    s.add_log({"verb": "block", "mac": "aa:bb"})
    s.save()

    s2 = State(p)
    assert s2.is_blocked("aa:bb") is True
    assert s2.rule_enabled("curfew") is False
    assert s2.rule_enabled("unknown-rule") is True
    assert s2.log[-1]["mac"] == "aa:bb"


def test_log_capped_at_500(tmp_path):
    s = State(str(tmp_path / "state.json"))
    for i in range(600):
        s.add_log({"n": i})
    assert len(s.log) == 500
    assert s.log[0]["n"] == 100


def test_legacy_flat_present_list_migrates_to_iphone_guard(tmp_path):
    import json
    from app.state import State
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"present": ["AA:BB:CC:DD:EE:01"]}))
    st = State(str(p))
    assert st.presence_for("iphone-guard") == {"aa:bb:cc:dd:ee:01"}
    assert st.presence_for("other") == set()


def test_block_records_timestamp_and_persists(tmp_path):
    from datetime import datetime
    p = str(tmp_path / "state.json")
    s = State(p)
    s.mark_blocked("AA:BB", "manual", at=datetime(2026, 1, 1, 12, 0))
    s.save()
    s2 = State(p)
    assert s2.blocked_since("aa:bb") == datetime(2026, 1, 1, 12, 0)
    s2.mark_unblocked("aa:bb")
    assert s2.blocked_since("aa:bb") is None


def test_legacy_blocked_without_timestamp_starts_clock_on_load(tmp_path):
    import json
    from datetime import datetime
    p = tmp_path / "state.json"
    p.write_text(json.dumps({"blocked": ["aa:bb"]}))
    before = datetime.now().replace(microsecond=0)
    s = State(str(p))
    assert s.is_blocked("aa:bb")
    assert s.blocked_since("aa:bb") >= before

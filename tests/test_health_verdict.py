from datetime import datetime, timedelta

from app.extensions.controller_health.verdict import last_hour, p95, verdict

t = datetime(2026, 12, 9, 12)
CALM = {"load1": 2, "mem_pct": 40}


def test_verdict_levels():
    ok = [(t, 0.4, True)] * 10
    assert verdict([], None)[0] == "Unknown"
    assert verdict(ok, {"load1": 2, "mem_pct": 40})[0] == "Healthy"
    assert verdict(ok, {"load1": 9, "mem_pct": 40}) == ("Strained", "load 9 ≥ 8")
    assert verdict(ok, {"load1": 2, "mem_pct": 96})[0] == "Unhealthy"
    assert (
        verdict(ok[:7] + [(t, 10, False)] * 3, {"load1": 2, "mem_pct": 40})[0]
        == "Unhealthy"
    )


def test_reasons_name_the_first_rule_that_fired():
    ok = [(t, 0.4, True)] * 10
    assert verdict(ok, {"load1": 2, "mem_pct": 88}) == ("Strained", "memory 88% ≥ 85%")
    assert verdict(ok, {"load1": 27.19, "mem_pct": 96}) == (
        "Unhealthy",
        "load 27.19 ≥ 16",
    )
    assert verdict(ok, {"load1": 2, "mem_pct": 95}) == ("Unhealthy", "memory 95% ≥ 95%")
    bad = ok[:7] + [(t, 10, False)] * 3
    assert verdict(bad, CALM) == ("Unhealthy", "last 3 fetches failed")
    one = ok[:9] + [(t, 0.4, False)]
    assert verdict(one, CALM) == ("Strained", "1 of the last 10 fetches failed")


def test_slow_fetches_strain():
    slow = [(t, 0.4, True)] * 18 + [(t, 6.0, True)] * 2
    assert verdict(slow, CALM) == ("Strained", "p95 fetch time 6s ≥ 5s")
    # older than an hour before the latest fetch: no longer counted
    old = [(t - timedelta(hours=2), 9.0, True)] * 5 + [(t, 0.4, True)] * 5
    assert verdict(old, CALM)[0] == "Healthy"


def test_fetch_data_alone_or_sample_alone_gives_a_verdict():
    assert verdict([(t, 0.4, True)], None)[0] == "Healthy"
    assert verdict([], {"load1": None, "mem_pct": 90})[0] == "Strained"
    assert verdict([], {"load1": None, "mem_pct": None})[0] == "Healthy"


def test_p95_nearest_rank():
    assert p95([]) is None
    assert p95([3.0]) == 3.0
    assert p95(list(range(1, 21))) == 19
    assert p95(list(range(1, 101))) == 95


def test_last_hour_is_relative_to_latest_fetch():
    rows = [
        (t - timedelta(minutes=61), 1.0, True),
        (t - timedelta(minutes=59), 2.0, True),
        (t, 3.0, True),
    ]
    assert last_hour(rows) == rows[1:]
    assert last_hour([]) == []

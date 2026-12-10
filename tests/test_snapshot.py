import threading
from datetime import datetime

from app.core.snapshot import ClientSnapshot


def test_refresh_success_stores_rows_and_status():
    snap = ClientSnapshot(
        lambda: ([{"mac": "aa"}], True), wall=lambda: datetime(2026, 12, 8, 12)
    )
    assert snap.refresh() is True
    assert snap.rows() == [{"mac": "aa"}]
    assert snap.status()["fetched_at"] == datetime(2026, 12, 8, 12)
    assert snap.status()["failures"] == 0


def test_failure_keeps_previous_rows_and_backs_off():
    results = iter([([{"mac": "aa"}], True), ([], False), ([], False)])
    snap = ClientSnapshot(lambda: next(results))
    snap.refresh()
    snap.refresh()
    snap.refresh()
    assert snap.rows() == [{"mac": "aa"}]
    assert snap.status()["failures"] == 2 and snap.status()["ok"] is False
    assert snap.next_delay(30) == 120


def test_backoff_capped_and_reset():
    results = iter([([], False)] * 5 + [([{"mac": "aa"}], True)])
    snap = ClientSnapshot(lambda: next(results))
    for _ in range(5):
        snap.refresh()
    assert snap.next_delay(30) == 300
    assert snap.refresh() is True
    assert snap.next_delay(30) == 30


def test_fetch_exception_counts_as_failure():
    def boom():
        raise RuntimeError("down")

    snap = ClientSnapshot(boom)
    assert snap.refresh() is False
    assert snap.status()["failures"] == 1
    assert snap.status()["ok"] is False


def test_refresh_is_single_flight():
    started, release = threading.Event(), threading.Event()
    calls = []

    def fetch():
        calls.append(1)
        started.set()
        release.wait(timeout=5)
        return [{"mac": "aa"}], True

    snap = ClientSnapshot(fetch)
    first, second = [], []
    t1 = threading.Thread(target=lambda: first.append(snap.refresh()))
    t1.start()
    assert started.wait(timeout=5)
    t2 = threading.Thread(target=lambda: second.append(snap.refresh()))
    t2.start()
    t2.join(timeout=5)
    release.set()
    t1.join(timeout=5)
    assert second == [False]
    assert first == [True]
    assert len(calls) == 1


def test_patch_updates_row_case_insensitive():
    snap = ClientSnapshot(lambda: ([{"mac": "aa"}], True))
    snap.refresh()
    snap.patch("AA", name="x")
    assert snap.rows()[0]["name"] == "x"


def test_rows_returns_copies():
    snap = ClientSnapshot(lambda: ([{"mac": "aa"}], True))
    snap.refresh()
    snap.rows()[0]["mac"] = "zz"
    assert snap.rows()[0]["mac"] == "aa"


def test_next_delay_survives_huge_failure_count():
    snap = ClientSnapshot(lambda: ([], False))
    snap._failures = 5000
    assert snap.next_delay(30) == 300


def test_refresh_logs_fetch_exception(capsys):
    def boom():
        raise RuntimeError("controller down")

    snap = ClientSnapshot(boom)
    assert snap.refresh() is False
    assert "controller down" in capsys.readouterr().out
    assert [ok for _, _, ok in snap.timings()] == [False]  # timed as a failure


def test_refresh_records_duration_and_timings():
    t = iter([10.0, 10.5, 20.0, 23.0])
    walls = iter([datetime(2026, 12, 9, 12), datetime(2026, 12, 9, 12, 1)])
    results = iter([([{"mac": "aa"}], True), ([], False)])
    snap = ClientSnapshot(
        lambda: next(results), wall=lambda: next(walls), timer=lambda: next(t)
    )
    assert snap.status()["duration_s"] is None and snap.timings() == []
    snap.refresh()
    assert snap.status()["duration_s"] == 0.5
    assert snap.status()["fetched_at"] == datetime(2026, 12, 9, 12)
    snap.refresh()
    assert snap.status()["duration_s"] == 3.0
    assert snap.timings() == [
        (datetime(2026, 12, 9, 12), 0.5, True),
        (datetime(2026, 12, 9, 12, 1), 3.0, False),
    ]


def test_timings_keep_the_last_120():
    snap = ClientSnapshot(lambda: ([], True))
    for _ in range(130):
        snap.refresh()
    assert len(snap.timings()) == 120

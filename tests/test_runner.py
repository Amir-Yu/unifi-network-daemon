import threading

from app.core.runner import Runner
from app.core.snapshot import ClientSnapshot


def make(fetch, tick=None, interval=30):
    ticks = []
    snap = ClientSnapshot(fetch)
    r = Runner(
        snap,
        tick or (lambda rows, ok: ticks.append((rows, ok))),
        threading.Lock(),
        interval,
    )
    return r, snap, ticks


def test_step_refreshes_even_when_rules_paused():
    r, snap, ticks = make(lambda: ([{"mac": "aa"}], True))
    r.step()
    assert snap.rows() == [{"mac": "aa"}] and ticks == []


def test_step_ticks_with_snapshot_rows_when_active():
    r, _, ticks = make(lambda: ([{"mac": "aa"}], True))
    r.resume_rules()
    r.step()
    assert ticks == [([{"mac": "aa"}], True)]


def test_step_passes_fetch_failure_to_tick():
    r, _, ticks = make(lambda: ([], False))
    r.resume_rules()
    r.step()
    assert ticks == [([], False)]


def test_step_returns_backoff_delay():
    r, _, _ = make(lambda: ([], False))
    assert r.step() == 60
    assert r.step() == 120


def test_tick_exception_does_not_kill_step(capsys):
    def boom(rows, ok):
        raise RuntimeError("nope")

    r, _, _ = make(lambda: ([{"mac": "aa"}], True), tick=boom)
    r.resume_rules()
    assert r.step() == 30
    assert "[ERROR]" in capsys.readouterr().out


def test_status_reports_rules_state():
    r, _, _ = make(lambda: ([], True))
    assert r.status()["running"] is False
    assert r.resume_rules() is True
    assert r.status()["running"] is True
    assert r.resume_rules() is False
    r.pause_rules()
    assert r.status()["running"] is False


def test_start_loop_is_idempotent_and_shutdown_stops_it():
    r, snap, _ = make(lambda: ([{"mac": "aa"}], True), interval=0.01)
    r.start_loop()
    t = r._thread
    r.start_loop()
    assert r._thread is t
    assert r.status()["fetching"] is True
    r.shutdown()
    assert r.status()["fetching"] is False
    assert snap.rows() == [{"mac": "aa"}]


def test_resume_rules_can_set_a_new_interval():
    r, _, _ = make(lambda: ([], True), interval=30)
    assert r.resume_rules(5) is True
    assert r.status()["interval"] == 5
    r.pause_rules()
    r.resume_rules()
    assert r.status()["interval"] == 5


def test_on_step_runs_while_rules_paused():
    calls = []
    snap = ClientSnapshot(lambda: ([{"mac": "aa"}], True))
    r = Runner(
        snap,
        lambda rows, ok: None,
        threading.Lock(),
        30,
        on_step=lambda: calls.append(snap.rows()),
    )
    r.step()
    r.resume_rules()
    r.step()
    assert calls == [[{"mac": "aa"}], [{"mac": "aa"}]]  # after each refresh


def test_on_step_exception_does_not_kill_step(capsys):
    def boom():
        raise RuntimeError("nope")

    snap = ClientSnapshot(lambda: ([], True))
    r = Runner(snap, lambda rows, ok: None, threading.Lock(), 30, on_step=boom)
    assert r.step() == 30
    assert "[ERROR]" in capsys.readouterr().out

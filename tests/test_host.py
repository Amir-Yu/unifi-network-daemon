import threading

from app.core.host import Host
from app.state import State


class FakeSnapshot:
    def rows(self):
        return [{"mac": "AA:BB"}, {"mac": "cc:dd"}]


def test_clients_adds_blocked_flag(tmp_path):
    st = State(str(tmp_path / "s.json"))
    st.mark_blocked("aa:bb", "manual")
    host = Host(client=None, state=st, snapshot=FakeSnapshot(), lock=threading.Lock())
    assert host.clients() == [
        {"mac": "AA:BB", "blocked": True},
        {"mac": "cc:dd", "blocked": False},
    ]
    assert host.registry is None and host.runner is None


def test_save_writes_state_under_lock(tmp_path):
    p = tmp_path / "s.json"
    lock = threading.Lock()
    st = State(str(p))
    held = []

    def save():
        held.append(lock.locked())
        State.save(st)

    st.save = save
    Host(client=None, state=st, snapshot=FakeSnapshot(), lock=lock).save()
    assert p.exists() and held == [True]


def test_mutate_runs_fn_and_saves_under_lock(tmp_path):
    p = tmp_path / "s.json"
    lock = threading.Lock()
    st = State(str(p))
    held = []

    def save():
        held.append(("save", lock.locked()))
        State.save(st)

    def fn():
        held.append(("fn", lock.locked()))
        st.mark_blocked("aa:bb", "manual")
        return 42

    st.save = save
    host = Host(client=None, state=st, snapshot=FakeSnapshot(), lock=lock)
    assert host.mutate(fn) == 42
    assert held == [("fn", True), ("save", True)]
    assert State(str(p)).is_blocked("aa:bb")
    assert not lock.locked()

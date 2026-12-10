from app.service_probe import ServiceProber


class SyncExecutor:
    """Runs submitted work inline so tests need no threads or sleeps."""
    def submit(self, fn, *args):
        fn(*args)


def make(open_ports, clock):
    calls = []

    def connect(ip, port, timeout):
        calls.append((ip, port))
        return (ip, port) in open_ports

    p = ServiceProber(ports=[(80, "http"), (443, "https"), (8123, "http")],
                      ttl=600, connect=connect, executor=SyncExecutor(),
                      clock=lambda: clock[0])
    return p, calls


def test_lists_open_web_ports_as_urls():
    clock = [1000.0]
    p, _ = make({("10.0.0.5", 443), ("10.0.0.5", 8123)}, clock)
    p.lookup("10.0.0.5")   # first call schedules the probe
    assert p.lookup("10.0.0.5") == [
        {"port": 443, "scheme": "https", "url": "https://10.0.0.5"},
        {"port": 8123, "scheme": "http", "url": "http://10.0.0.5:8123"},
    ]


def test_results_are_cached_until_ttl():
    clock = [1000.0]
    p, calls = make({("10.0.0.5", 80)}, clock)
    p.lookup("10.0.0.5")
    n = len(calls)
    p.lookup("10.0.0.5")
    assert len(calls) == n            # cached, no new probe
    clock[0] += 601
    p.lookup("10.0.0.5")
    assert len(calls) == 2 * n        # stale -> re-probed


def test_unknown_ip_returns_empty_until_probed():
    class Never:
        def submit(self, fn, *a):
            pass
    p = ServiceProber(connect=lambda *a: True, executor=Never())
    assert p.lookup("10.0.0.9") == []
    assert p.lookup("") == [] and p.lookup(None) == []


def test_no_duplicate_probe_while_one_is_pending():
    submitted = []

    class Queue:
        def submit(self, fn, *a):
            submitted.append(a)
    p = ServiceProber(connect=lambda *a: True, executor=Queue())
    p.lookup("10.0.0.5")
    p.lookup("10.0.0.5")
    assert len(submitted) == 1


def test_extended_scan_finds_self_hosted_ports_and_caches_apart():
    p = ServiceProber(connect=lambda ip, port, t: port in (80, 3000),
                      extended_ports=[(80, "http"), (3000, "http")],
                      executor=type("Now", (), {"submit": lambda self, f, *a: f(*a)})())
    assert [s["port"] for s in p.lookup("10.0.0.5")] == [80]
    assert [s["port"] for s in p.lookup("10.0.0.5", extended=True)] == [80, 3000]
    assert [s["port"] for s in p.lookup("10.0.0.5")] == [80]


def test_without_extended_ports_extended_equals_basic():
    p = ServiceProber(connect=lambda ip, port, t: port in (80, 3000),
                      executor=type("Now", (), {"submit": lambda self, f, *a: f(*a)})())
    assert [s["port"] for s in p.lookup("10.0.0.5", extended=True)] == [80]


def test_real_scheme_overrides_the_port_tables_guess():
    # The table says 5001 is https; the device actually speaks plain http.
    p = ServiceProber(ports=[(5001, "https")], connect=lambda ip, port, t: True,
                      executor=SyncExecutor(), detect_tls=lambda ip, port: False)
    p.lookup("10.0.0.9")
    assert p.lookup("10.0.0.9") == [
        {"port": 5001, "scheme": "http", "url": "http://10.0.0.9:5001"},
    ]

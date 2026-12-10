import hashlib

from app.extensions.self_hosted.fingerprint import MAX_BODY, Fingerprinter, read_capped
from app.extensions.self_hosted.signatures import Signature

SIGS = [
    Signature("Jellyfin", ports=((8096, "http"),),
              endpoint={"path": "/System/Info/Public", "contains": "ProductName"}),
    Signature("Icon", favicon=hashlib.sha256(b"ICO").hexdigest()[:16]),
]


class Inline:
    def submit(self, fn, *a):
        fn(*a)


class Queue:
    def __init__(self):
        self.jobs = []

    def submit(self, fn, *a):
        self.jobs.append((fn, a))


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def page(title="Hello", server="nginx"):
    return 200, {"Server": server}, f"<html><title>{title}</title></html>".encode()


def make(fetch, **kw):
    return Fingerprinter(SIGS, fetch=fetch, executor=kw.pop("executor", Inline()), **kw)


def test_lookup_returns_none_then_signals_after_probe():
    q = Queue()
    fp = make(lambda u, t: page(), executor=q)
    assert fp.lookup("10.0.0.5", 80, "http") is None
    fn, a = q.jobs.pop()
    fn(*a)
    got = fp.lookup("10.0.0.5", 80, "http")
    assert (got.title, got.server, got.port) == ("Hello", "nginx", 80)


def test_title_truncated_and_whitespace_collapsed():
    fp = make(lambda u, t: page("x" * 500))
    fp.lookup("10.0.0.5", 80, "http")
    assert len(fp.lookup("10.0.0.5", 80, "http").title) == 200


def test_endpoint_probe_hits_with_version():
    def fetch(url, t):
        if url.endswith("/System/Info/Public"):
            return 200, {}, b'{"ProductName": "Jellyfin Server", "Version": "10.8.1"}'
        return page()
    fp = make(fetch)
    fp.lookup("10.0.0.5", 8096, "http")
    got = fp.lookup("10.0.0.5", 8096, "http")
    assert got.endpoint_hits == ("Jellyfin",) and got.version == "10.8.1"


def test_endpoint_miss_and_other_port_not_probed():
    seen = []
    def fetch(url, t):
        seen.append(url)
        return 404, {}, b"nope"
    fp = make(fetch)
    fp.lookup("10.0.0.5", 8096, "http")
    assert fp.lookup("10.0.0.5", 8096, "http").endpoint_hits == ()
    seen.clear()
    fp.lookup("10.0.0.5", 3000, "http")
    assert not any("System/Info" in u for u in seen)


def test_favicon_hash():
    def fetch(url, t):
        return (200, {}, b"ICO") if url.endswith("favicon.ico") else page()
    fp = make(fetch)
    fp.lookup("10.0.0.5", 80, "http")
    assert fp.lookup("10.0.0.5", 80, "http").favicon == SIGS[1].favicon


def test_read_capped_stops_at_limit():
    class R:
        def iter_content(self, n):
            for _ in range(1000):
                yield b"x" * n
    assert len(read_capped(R())) == MAX_BODY


def test_failure_cached_empty_and_retried_after_ttl():
    calls, clock = [], Clock()
    def fetch(url, t):
        calls.append(url)
        raise OSError("boom")
    fp = make(fetch, ttl=60, clock=clock)
    fp.lookup("10.0.0.5", 80, "http")
    got = fp.lookup("10.0.0.5", 80, "http")
    assert got.title == "" and got.endpoint_hits == ()
    n = len(calls)
    fp.lookup("10.0.0.5", 80, "http")
    assert len(calls) == n
    clock.t = 61
    fp.lookup("10.0.0.5", 80, "http")
    assert len(calls) > n


def test_never_probes_inline():
    calls = []
    fp = make(lambda u, t: calls.append(u) or page(), executor=Queue())
    fp.lookup("10.0.0.5", 80, "http")
    assert calls == []

"""Background fingerprinting of open web ports: fetch signals, cache them.

lookup() never touches the network on the caller's thread; it returns the
last known signals and schedules a (re)probe when they are missing or stale.
The TLS-certificate signal is not collected (no certificate parser is
installed); Signals.cert stays empty.
"""

import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
import urllib3

from app.extensions.self_hosted.identify import Signals
from app.extensions.self_hosted.signatures import Signature

MAX_BODY = 64 * 1024
MAX_TITLE = 200
_TITLE = re.compile(rb"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def read_capped(response) -> bytes:
    """At most MAX_BODY bytes of a streamed response."""
    out = b""
    for chunk in response.iter_content(8192):
        out += chunk
        if len(out) >= MAX_BODY:
            return out[:MAX_BODY]
    return out


def http_get(url: str, timeout: float) -> tuple[int, dict, bytes]:
    """One read-only GET: no credentials, no redirects, TLS not verified (LAN
    services are self-signed), body capped."""
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    with requests.get(
        url, timeout=timeout, verify=False, allow_redirects=False, stream=True
    ) as r:
        return r.status_code, dict(r.headers), read_capped(r)


def _title(body: bytes) -> str:
    m = _TITLE.search(body)
    text = m.group(1).decode("utf-8", "replace") if m else ""
    return " ".join(text.split())[:MAX_TITLE]


def _version(body: bytes) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    if isinstance(data, dict):
        for key in ("Version", "version"):
            if isinstance(data.get(key), (str, int, float)):
                return str(data[key])[:40]
    return ""


class Fingerprinter:
    def __init__(self, sigs, ttl=3600, timeout=2.0, fetch=None, executor=None, clock=None):
        self.sigs: list[Signature] = list(sigs)
        self.ttl = ttl
        self.timeout = timeout
        self._fetch = fetch or http_get
        self._executor = executor or ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="fingerprint"
        )
        self._clock = clock or time.monotonic
        self._cache = {}  # (ip, port) -> (at, Signals)
        self._pending = set()
        self._lock = threading.Lock()

    def set_signatures(self, sigs) -> None:
        self.sigs = list(sigs)

    def set_ttl(self, seconds: float) -> None:
        self.ttl = seconds

    def lookup(self, ip: str, port: int, scheme: str) -> Signals | None:
        key = (ip, port)
        with self._lock:
            hit = self._cache.get(key)
            stale = hit is None or self._clock() - hit[0] > self.ttl
            go = stale and key not in self._pending
            if go:
                self._pending.add(key)
        if go:
            self._executor.submit(self._probe, ip, port, scheme)
            with self._lock:
                hit = self._cache.get(key)
        return hit[1] if hit else None

    def _get(self, base: str, path: str):
        try:
            return self._fetch(base + path, self.timeout)
        except Exception:  # noqa: BLE001 - any failure just means no signal
            return None

    def _probe(self, ip: str, port: int, scheme: str) -> None:
        signals = Signals(port, scheme)
        try:
            signals = self._collect(ip, port, scheme)
        finally:
            with self._lock:
                self._cache[(ip, port)] = (self._clock(), signals)
                self._pending.discard((ip, port))

    def _collect(self, ip: str, port: int, scheme: str) -> Signals:
        base = f"{scheme}://{ip}:{port}"
        title = server = favicon = version = ""
        root = self._get(base, "/")
        if root:
            title = _title(root[2])
            server = str(root[1].get("Server", ""))[:100]
        hits = []
        for sig in self.sigs:
            ep = sig.endpoint
            if not ep or (sig.ports and port not in {p for p, _ in sig.ports}):
                continue
            got = self._get(base, ep["path"])
            if got and got[0] == 200 and ep["contains"].encode() in got[2]:
                hits.append(sig.name)
                version = version or _version(got[2])
        if any(s.favicon for s in self.sigs):
            ico = self._get(base, "/favicon.ico")
            if ico and ico[0] == 200 and ico[2]:
                favicon = hashlib.sha256(ico[2]).hexdigest()[:16]
        return Signals(port, scheme, title, server, favicon, "", tuple(hits), version)

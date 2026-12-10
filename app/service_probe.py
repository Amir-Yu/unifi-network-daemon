"""Discover which LAN clients serve a web UI, so the dashboard can link them.

A plain TCP connect per port is enough to tell "something listens here" and
costs nothing on the client. Probes run in a background pool and are cached,
so rendering the Clients tab never waits on the network: the first view shows
no links, and they appear on the next refresh.
"""

import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor

# (port, scheme). Common web UIs on a home LAN: routers/NAS/printers on 80/443,
# Home Assistant 8123, assorted dashboards on 8080/8443/8000/5000.
DEFAULT_PORTS = [
    (80, "http"),
    (443, "https"),
    (8080, "http"),
    (8443, "https"),
    (8123, "http"),
    (8000, "http"),
    (5000, "http"),
]
DEFAULT_PORT_FOR = {"http": 80, "https": 443}


def tcp_open(ip, port, timeout):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def speaks_tls(ip, port, timeout=1.5):
    """True if a TLS handshake succeeds (certificate not checked), else False."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((ip, port), timeout=timeout) as raw:
            with ctx.wrap_socket(raw):
                return True
    except (OSError, ssl.SSLError):
        return False


class ServiceProber:
    def __init__(
        self,
        ports=None,
        ttl=600,
        timeout=0.5,
        connect=None,
        executor=None,
        clock=None,
        extended_ports=None,
        detect_tls=None,
    ):
        self.ports = ports or DEFAULT_PORTS
        # The extended scan's list comes from the caller (the Self-Hosted
        # signature table); without one it is the same as the basic scan.
        self.extended_ports = extended_ports or self.ports
        # Optional (ip, port) -> bool. The port table's scheme is only a guess
        # (Synology's 5001 is https by default, but plenty of apps use it for
        # plain http), so when given, the real scheme is checked per open port.
        self._detect_tls = detect_tls
        self.ttl = ttl
        self.timeout = timeout
        self._connect = connect or tcp_open
        self._executor = executor or ThreadPoolExecutor(
            max_workers=8, thread_name_prefix="probe"
        )
        self._clock = clock or time.monotonic
        self._cache = {}  # (ip, extended) -> (probed_at, [service, ...])
        self._pending = set()
        self._lock = threading.Lock()

    def lookup(self, ip, extended=False):
        """Cached web services for ip; schedules a (re)probe when stale.

        extended also tries the self-hosted ports. Basic and extended results
        are cached apart, so switching modes never shows the other's data."""
        if not ip:
            return []
        key = (ip, bool(extended))
        with self._lock:
            hit = self._cache.get(key)
            stale = hit is None or self._clock() - hit[0] > self.ttl
            if stale and key not in self._pending:
                self._pending.add(key)
                schedule = True
            else:
                schedule = False
        if schedule:
            self._executor.submit(self._probe, ip, bool(extended))
            with self._lock:
                hit = self._cache.get(key)
        return list(hit[1]) if hit else []

    def _probe(self, ip, extended=False):
        found = []
        try:
            for port, scheme in self.extended_ports if extended else self.ports:
                if self._connect(ip, port, self.timeout):
                    if self._detect_tls is not None:
                        scheme = "https" if self._detect_tls(ip, port) else "http"
                    suffix = "" if DEFAULT_PORT_FOR.get(scheme) == port else f":{port}"
                    found.append(
                        {
                            "port": port,
                            "scheme": scheme,
                            "url": f"{scheme}://{ip}{suffix}",
                        }
                    )
        finally:
            with self._lock:
                self._cache[(ip, extended)] = (self._clock(), found)
                self._pending.discard((ip, extended))

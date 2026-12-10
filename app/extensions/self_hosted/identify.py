"""Pure service identification: signals + signature table -> one Service."""

import re
from dataclasses import dataclass

from app.extensions.self_hosted.signatures import Signature

# Ports half the LAN answers on say nothing about the app behind them.
GENERIC_PORTS = {80, 443, 8080, 8443}
LEVELS = ("guess", "likely", "certain")
UNKNOWN = "n/a"
# Titles every web server shows; they name nothing.
GENERIC_TITLES = re.compile(
    r"^(index of\b.*|welcome to .*|it works!?|test page.*|login|log in|sign in|home|"
    r"untitled|document|default web site.*|\d{3}\b.*|not found|forbidden|error.*|"
    r"loading\.*|redirecting\.*|\W*)$",
    re.IGNORECASE,
)


def _usable_title(title: str) -> str:
    t = " ".join((title or "").split())[:60]
    return "" if GENERIC_TITLES.match(t) else t


@dataclass(frozen=True)
class Signals:
    port: int
    scheme: str
    title: str = ""
    server: str = ""
    favicon: str = ""
    cert: str = ""
    endpoint_hits: tuple[str, ...] = ()
    version: str = ""


@dataclass(frozen=True)
class Service:
    name: str
    confidence: str
    why: str
    port: int
    scheme: str
    url: str
    version: str = ""
    label: str | None = None
    conflict: str | None = None
    raw_title: str = ""


def _url(ip: str, sig: Signals) -> str:
    default = {"http": 80, "https": 443}.get(sig.scheme)
    return f"{sig.scheme}://{ip}" + ("" if sig.port == default else f":{sig.port}")


def _has(pattern: str | None, text: str) -> bool:
    return bool(pattern and text and re.search(pattern, text, re.IGNORECASE))


def _matches(
    sig: Signature, s: Signals, hostname: str, port_owners: dict | None = None
) -> list[tuple[str, str]]:
    """(kind, strength) for each signal of `s` that fits `sig`, strongest first."""
    found = []
    if sig.name in s.endpoint_hits:
        found.append(("endpoint", "certain"))
    if sig.favicon and sig.favicon == s.favicon:
        found.append(("favicon", "likely"))
    if _has(sig.title, s.title):
        found.append(("title", "likely"))
    if _has(sig.title, s.server):
        found.append(("server header", "likely"))
    if _has(sig.cert, s.cert):
        found.append(("certificate", "likely"))
    # a host runs many services: its name only counts for the port the app uses
    if _has(sig.hostname, hostname) and (not sig.ports or s.port in {p for p, _ in sig.ports}):
        found.append(("hostname", "guess"))
    # the scheme is detected live, so the table's scheme is only a hint: match the port
    key = s.port
    # a default port counts only when this app alone claims it and it is not
    # a port everything uses
    if key in {p for p, _ in sig.ports} and s.port not in GENERIC_PORTS and (port_owners or {}).get(key, 1) == 1:
        found.append(("default port", "guess"))
    return found


def _score(found: list[tuple[str, str]]) -> tuple[str, str]:
    if not found:
        return "guess", ""
    level = LEVELS.index(max((f[1] for f in found), key=LEVELS.index))
    # two or more agreeing signals raise one level, capped at certain
    level = min(level + (1 if len(found) > 1 else 0), 2)
    return LEVELS[level], " + ".join(k for k, _ in found)


def identify(
    ip: str,
    signals: Signals,
    sigs: list[Signature],
    hostname: str = "",
    label: str | None = None,
) -> Service:
    base = dict(port=signals.port, scheme=signals.scheme, url=_url(ip, signals))
    if label:
        return Service(label, "certain", "set by you", label=label, **base)
    owners: dict = {}
    for sig in sigs:
        for port in {p for p, _ in sig.ports}:
            owners[port] = owners.get(port, 0) + 1
    scored, hints = [], []
    for sig in sigs:
        found = _matches(sig, signals, hostname, owners)
        if [k for k, _ in found] == ["default port"]:
            hints.append(sig.name)  # a port alone is a hint, not a name
        elif found:
            conf, why = _score(found)
            scored.append((LEVELS.index(conf), len(found), sig, conf, why))
    if not scored:
        # an educated guess beats "unknown": name it after its own page title
        title = _usable_title(signals.title)
        if title:
            return Service(title, "guess", "page title (no signature matched)",
                           raw_title=signals.title, **base)
        why = f"port {signals.port} is often {', '.join(hints)}" if hints else "no signature matched"
        return Service(UNKNOWN, "guess", why, raw_title=signals.title, **base)
    # an endpoint hit outranks everything: it names the app outright
    scored.sort(key=lambda t: (any(k == "endpoint" for k, _ in _matches(t[2], signals, hostname, owners)), t[0], t[1]), reverse=True)
    _, _, sig, conf, why = scored[0]
    rivals = [t[2].name for t in scored[1:] if t[3] != "guess"]  # a port-only match is not a conflict
    return Service(
        sig.name, conf, why, version=signals.version if sig.name in signals.endpoint_hits else "",
        conflict=("also matched: " + ", ".join(rivals)) if rivals else None,
        raw_title=signals.title, **base,
    )

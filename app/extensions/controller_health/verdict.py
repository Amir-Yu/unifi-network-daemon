"""The controller's health verdict (spec §12). Pure: no I/O, no clock.

Thresholds are tuned for a 4-core UDR7. Rules are checked worst level first,
in the order below; the reason names the first one that fired.
"""

import math
from datetime import datetime, timedelta

LOAD_WARN = 8
LOAD_CRIT = 16
MEM_WARN = 85
MEM_CRIT = 95
LATENCY_WARN_S = 5

Timing = tuple[datetime, float, bool]


def p95(values: list[float]) -> float | None:
    """Nearest-rank 95th percentile; None without data."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def last_hour(timings: list[Timing]) -> list[Timing]:
    """The fetches within an hour of the latest one (no wall clock needed)."""
    if not timings:
        return []
    since = timings[-1][0] - timedelta(hours=1)
    return [t for t in timings if t[0] >= since]


def _n(value) -> str:
    return f"{value:g}"


def _unhealthy(timings: list[Timing], sample: dict) -> str | None:
    if len(timings) >= 3 and not any(ok for _, _, ok in timings[-3:]):
        return "last 3 fetches failed"
    load, mem = sample.get("load1"), sample.get("mem_pct")
    if load is not None and load >= LOAD_CRIT:
        return f"load {_n(load)} ≥ {LOAD_CRIT}"
    if mem is not None and mem >= MEM_CRIT:
        return f"memory {_n(mem)}% ≥ {MEM_CRIT}%"
    return None


def _strained(timings: list[Timing], sample: dict) -> str | None:
    failed = sum(1 for _, _, ok in timings[-10:] if not ok)
    if failed:
        return f"{failed} of the last 10 fetches failed"
    slow = p95([d for _, d, _ in last_hour(timings)])
    if slow is not None and slow >= LATENCY_WARN_S:
        return f"p95 fetch time {_n(round(slow, 2))}s ≥ {LATENCY_WARN_S}s"
    load, mem = sample.get("load1"), sample.get("mem_pct")
    if load is not None and load >= LOAD_WARN:
        return f"load {_n(load)} ≥ {LOAD_WARN}"
    if mem is not None and mem >= MEM_WARN:
        return f"memory {_n(mem)}% ≥ {MEM_WARN}%"
    return None


def verdict(timings: list[Timing], latest_sample: dict | None) -> tuple[str, str]:
    """(level, reason): Unknown | Healthy | Strained | Unhealthy."""
    if not timings and latest_sample is None:
        return "Unknown", "no data yet"
    sample = latest_sample or {}
    reason = _unhealthy(timings, sample)
    if reason:
        return "Unhealthy", reason
    reason = _strained(timings, sample)
    if reason:
        return "Strained", reason
    return "Healthy", "all checks within limits"

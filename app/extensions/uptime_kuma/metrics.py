"""Fetch and parse Uptime Kuma's Prometheus `/metrics` (read-only)."""

import re

import requests

MAX_BODY = 2_000_000
STATUS = {0: "down", 1: "up", 2: "pending", 3: "maintenance"}
_LINE = re.compile(r"^(monitor_\w+)\{(.*)\}\s+(-?[\d.eE+-]+|NaN)\s*$")
_LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def parse_metrics(text: str) -> list[dict]:
    """One dict per monitor: name, type, target, status, response_ms, cert_days."""
    found: dict[tuple, dict] = {}
    for line in text.splitlines():
        m = _LINE.match(line)
        if m is None:
            continue
        metric, raw, value = m.groups()
        labels = {k: v.replace('\\"', '"') for k, v in _LABEL.findall(raw)}
        try:
            num = float(value)
        except ValueError:
            continue
        if num != num:  # NaN: Kuma has no reading yet
            continue
        key = (labels.get("monitor_name", ""), labels.get("monitor_type", ""))
        mon = found.setdefault(
            key,
            {"name": key[0], "type": key[1], "status": "pending",
             "response_ms": None, "cert_days": None, "target": ""},
        )
        target = next(
            (labels[k] for k in ("monitor_url", "monitor_hostname")
             if labels.get(k) not in (None, "", "null")),
            "",
        )
        port = labels.get("monitor_port")
        if target and port not in (None, "", "null") and "://" not in target:
            target = f"{target}:{port}"
        mon["target"] = mon["target"] or target
        if metric == "monitor_status":
            mon["status"] = STATUS.get(int(num), "pending")
        elif metric == "monitor_response_time":
            mon["response_ms"] = num if num >= 0 else None
        elif metric == "monitor_cert_days_remaining":
            mon["cert_days"] = int(num)
    return list(found.values())


def make_fetch(base_url: str, api_key: str, verify=True, timeout: float = 10):
    """A fetch() -> (monitors, error). Basic auth: empty user, API key as password."""
    url = base_url.rstrip("/") + "/metrics"

    def fetch() -> tuple[list[dict], str]:
        try:
            with requests.get(
                url, auth=("", api_key), timeout=timeout, verify=verify,
                allow_redirects=False, stream=True,
            ) as r:
                if r.status_code in (401, 403):
                    return [], "Uptime Kuma rejected the API key"
                if r.status_code != 200:
                    return [], f"Uptime Kuma answered HTTP {r.status_code}"
                body = b""
                for chunk in r.iter_content(8192):
                    body += chunk
                    if len(body) >= MAX_BODY:
                        break
        except requests.RequestException as e:
            return [], f"cannot reach Uptime Kuma ({type(e).__name__})"
        return parse_metrics(body.decode("utf-8", "replace")), ""

    return fetch

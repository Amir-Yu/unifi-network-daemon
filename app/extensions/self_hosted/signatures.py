"""The service signature table: built-in YAML plus an optional owner override.

Entries merge by name (the override replaces or adds). A bad entry is skipped
and logged; a bad file is ignored. Neither may stop the extension."""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

_SCHEMES = ("http", "https")
_REGEX_FIELDS = ("title", "cert", "hostname")


@dataclass(frozen=True)
class Signature:
    name: str
    ports: tuple[tuple[int, str], ...] = ()
    endpoint: dict | None = None  # {"path": str, "contains": str}
    title: str | None = None  # case-insensitive regexes
    favicon: str | None = None
    cert: str | None = None
    hostname: str | None = None


def _parse(raw) -> Signature:
    """One entry to a Signature; raises ValueError when it is unusable."""
    if not isinstance(raw, dict):
        raise ValueError("not a mapping")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name is required")
    ports = raw.get("ports") or []
    if not isinstance(ports, list):
        raise ValueError("ports must be a list")
    parsed = []
    for p in ports:
        ok = isinstance(p, (list, tuple)) and len(p) == 2
        if not ok or isinstance(p[0], bool) or not isinstance(p[0], int):
            raise ValueError(f"bad port {p!r}")
        if p[1] not in _SCHEMES:
            raise ValueError(f"bad scheme {p[1]!r}")
        parsed.append((p[0], p[1]))
    endpoint = raw.get("endpoint")
    if endpoint is not None and not (
        isinstance(endpoint, dict)
        and isinstance(endpoint.get("path"), str)
        and isinstance(endpoint.get("contains"), str)
    ):
        raise ValueError("endpoint needs path and contains")
    fields = {}
    for key in _REGEX_FIELDS:
        value = raw.get(key)
        if value is not None:
            if not isinstance(value, str):
                raise ValueError(f"{key} must be text")
            try:
                re.compile(value)
            except re.error as e:
                raise ValueError(f"{key} is not a valid regex: {e}") from None
        fields[key] = value
    favicon = raw.get("favicon")
    if favicon is not None and not isinstance(favicon, str):
        raise ValueError("favicon must be text")
    return Signature(
        name.strip(), tuple(parsed), endpoint, favicon=favicon, **fields
    )


def _read(path: Path, log) -> list[Signature]:
    try:
        data = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as e:
        log.error("signatures file %s ignored: %s", path, e)
        return []
    if not isinstance(data, list):
        log.error("signatures file %s ignored: expected a list", path)
        return []
    out = []
    for i, raw in enumerate(data):
        try:
            out.append(_parse(raw))
        except ValueError as e:
            log.warning("signatures %s: entry %d skipped: %s", path.name, i, e)
    return out


def load_signatures(
    builtin: Path, override: Path | None = None, log=logging.getLogger(__name__)
) -> list[Signature]:
    merged = {s.name: s for s in _read(builtin, log)}
    if override is not None and Path(override).is_file():
        for s in _read(Path(override), log):
            merged[s.name] = s
    return list(merged.values())


def extended_ports(sigs: list[Signature]) -> list[tuple[int, str]]:
    return sorted({p for s in sigs for p in s.ports})

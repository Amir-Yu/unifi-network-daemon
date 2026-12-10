"""Row helpers shared by the extensions' tables (pure, no I/O)."""

from typing import Any, Callable


def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def display_name(c: dict) -> tuple[str, bool]:
    """(name, True) when the user named the client, else the best fallback."""
    name = _s(c.get("name"))
    if name:
        return name, True
    for key in ("hostname", "oui", "mac"):
        text = _s(c.get(key))
        if text:
            return text, False
    return "", False


def sort_rows(rows: list[dict], key: Callable, desc: bool) -> list[dict]:
    """Stable sort; rows whose key is None or "" go last in both directions."""
    keyed = [(key(r), r) for r in rows]
    present = [(k, r) for k, r in keyed if k is not None and k != ""]
    missing = [r for k, r in keyed if k is None or k == ""]
    present.sort(
        key=lambda kr: kr[0], reverse=desc
    )  # reverse keeps ties in input order
    return [r for _, r in present] + missing

"""Points for a server-rendered inline-SVG `<polyline>` (no JS, no deps)."""


def sparkline(values: list[float | None], width: int = 160, height: int = 32) -> str:
    """`"x,y x,y …"` scaled to the series' min/max, the max at the top.

    x follows each value's position in the series, so a missing value (None)
    is skipped without closing up the time axis. "" for fewer than 2 values.
    """
    points = [(i, v) for i, v in enumerate(values) if v is not None]
    if len(points) < 2:
        return ""
    lo = min(v for _, v in points)
    hi = max(v for _, v in points)
    step = width / (len(values) - 1)
    out = []
    for i, v in points:
        y = height / 2 if hi == lo else height - (v - lo) / (hi - lo) * height
        out.append(f"{i * step:.1f},{y:.1f}")
    return " ".join(out)

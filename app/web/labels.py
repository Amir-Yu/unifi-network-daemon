"""Human wording for log verbs and durations (templates only)."""

_BY = {
    "block": "Blocked",
    "unblock": "Unblocked",
    "kick": "Kicked",
    "report": "Reported",
    "notify": "Notified",
}

_FIXED = {
    "would_block": "Would block (dry run)",
    "would_unblock": "Would unblock (dry run)",
    "would_kick": "Would kick (dry run)",
    "block_failed": "Block failed",
    "unblock_failed": "Unblock failed",
    "kick_failed": "Kick failed",
    "connected": "Joined the network",
    "disconnected": "Left the network",
    "expire_unblock": "Block expired",
    "expire_unblock_failed": "Block expiry failed",
    "manual_block": "Blocked manually",
    "manual_unblock": "Unblocked manually",
    "manual_kick": "Kicked manually",
    "manual_rename": "Renamed manually",
    "released": "Released manually in UniFi",
    "released_cleared": "Release cleared",
    "health_changed": "Controller health changed",  # message carries the level
}


def verb_label(verb: str, ext_name: str = "") -> str:
    if verb in _BY:
        return f"{_BY[verb]} by {ext_name}" if ext_name else _BY[verb]
    return _FIXED.get(verb) or str(verb).replace("_", " ").capitalize()


def duration(seconds: float) -> str:
    """Short human span: under a minute in seconds, else whole minutes."""
    seconds = int(seconds)
    return f"{seconds}s" if seconds < 60 else f"{seconds // 60} min"

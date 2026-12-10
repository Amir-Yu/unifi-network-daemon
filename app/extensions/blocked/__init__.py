from app.extensions.blocked.extension import DEFAULT_TTL_DAYS, BlockedExtension


def make(deps):
    return BlockedExtension(deps["block_ttl_days"])


__all__ = ["BlockedExtension", "DEFAULT_TTL_DAYS", "make"]

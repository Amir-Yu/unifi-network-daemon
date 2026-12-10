from app.extensions.iphone_guard.extension import IphoneGuardExtension


def make(deps):
    return IphoneGuardExtension()


__all__ = ["IphoneGuardExtension", "make"]

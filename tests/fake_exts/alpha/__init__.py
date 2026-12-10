"""Fixture extension package for registry discovery tests."""

from app.extensions.base import Extension


class Alpha(Extension):
    id = "alpha"
    name = "Alpha"


def make(deps):
    ext = Alpha()
    ext.deps = deps
    return ext

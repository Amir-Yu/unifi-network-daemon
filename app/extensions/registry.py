"""Discovers extension packages and answers which ones are on."""

import importlib
import pkgutil
from pathlib import Path

from app.extensions.base import Extension


class Registry:
    def __init__(self, extensions: list[Extension], state):
        self.state = state
        self._by_id = {e.id: e for e in extensions}

    @classmethod
    def discover(cls, state, deps: dict, package: str = "app.extensions") -> "Registry":
        """Import each subpackage of `package` and call its make(deps)."""
        pkg = importlib.import_module(package)
        found = []
        for info in pkgutil.iter_modules(pkg.__path__):
            if not info.ispkg or info.name.startswith("_"):
                continue
            module = importlib.import_module(f"{package}.{info.name}")
            ext = module.make(deps)
            ext.template_dir = Path(module.__file__).parent / "templates"
            found.append(ext)
        return cls(found, state)

    def all(self) -> list[Extension]:
        return sorted(self._by_id.values(), key=lambda e: (e.order, e.name))

    def enabled(self) -> list[Extension]:
        return [e for e in self.all() if self.is_enabled(e.id)]

    def get(self, ext_id: str) -> Extension | None:
        return self._by_id.get(ext_id)

    def is_enabled(self, ext_id: str) -> bool:
        ext = self.get(ext_id)
        if ext is None:
            return False
        return ext.core or self.state.ext_enabled(ext_id)

    def set_enabled(self, ext_id: str, on: bool) -> None:
        ext = self.get(ext_id)
        if ext is None:
            raise ValueError(f"unknown extension {ext_id!r}")
        if ext.core:
            raise ValueError(f"{ext_id} is core and cannot be turned off")
        self.state.set_ext_enabled(ext_id, on)

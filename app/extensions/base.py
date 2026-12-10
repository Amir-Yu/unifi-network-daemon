"""The extension contract.

An extension declares only what it uses; every member except identity has a
default that contributes nothing.
"""

import copy
import re
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from app.core.macs import normalize_mac

_MISSING = object()


@dataclass(frozen=True)
class Field:
    key: str
    type: Literal["mac_list", "number", "text", "bool", "choice"]
    label: str
    help: str = ""
    default: Any = None
    min: float | None = None
    choices: tuple[tuple[str, str], ...] = ()  # (value, label) for type "choice"

    def coerce(self, value: Any) -> Any:
        """Validate a submitted value; raises ValueError when it is unusable."""
        return getattr(self, f"_coerce_{self.type}")(value)

    def _coerce_mac_list(self, value):
        if isinstance(value, str):
            value = re.split(r"[,\s]+", value)
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{self.key}: expected a list of MACs")
        out = []
        for item in value:
            mac = str(item).strip().lower()
            if mac and mac not in out:
                out.append(normalize_mac(mac))
        return out

    def _coerce_number(self, value):
        if value is None or isinstance(value, bool):
            raise ValueError(f"{self.key}: expected a number")
        try:
            num = float(str(value).strip())
        except ValueError:
            raise ValueError(f"{self.key}: expected a number") from None
        if not math.isfinite(num):
            raise ValueError(f"{self.key}: expected a finite number")
        if self.min is not None and num < self.min:
            raise ValueError(f"{self.key}: must be at least {self.min:g}")
        return int(num) if num.is_integer() else num

    def _coerce_bool(self, value):
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("true", "false"):
            return text == "true"
        raise ValueError(f"{self.key}: expected true or false")

    def _coerce_choice(self, value):
        text = str(value).strip()
        if text not in {v for v, _ in self.choices}:
            raise ValueError(f"{self.key}: must be one of " + ", ".join(v for v, _ in self.choices))
        return text

    def _coerce_text(self, value):
        return "" if value is None else str(value).strip()


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    template: str  # Jinja name rendered with `c` (client row) and `host`
    sort_key: Callable[[dict], Any] | None = None


@dataclass(frozen=True)
class RowAction:
    label: str
    command: str
    confirm: str | None = None


class UnknownCommand(Exception):
    pass


class Extension:
    id: str
    name: str
    description: str = ""
    core: bool = False
    order: int = 100
    settings: list[Field] = []
    tab_template: str | None = None
    template_dir: Path | None = None  # set by the registry

    def tab_context(self, host, args: dict) -> dict:
        return {}

    def pin_label(self, host, key: str) -> str | None:
        """Tab-bar label for the pin `<id>/<key>`, or None to skip it."""
        return None

    def client_columns(self, host) -> list[Column]:
        return []

    def row_actions(self, host, client: dict) -> list[RowAction]:
        return []

    def badges(self, host, client: dict) -> list[str]:
        return []

    def annotate(self, host, client: dict) -> dict:
        """Extra fields merged into a Clients row, for this extension's own
        column templates to read (e.g. Web Ports' `services`)."""
        return {}

    def tick(self, clients: list[dict], ctx) -> list:
        return []

    def watches(self, ctx) -> list[str]:
        return []

    def handle(self, host, command: str, payload: dict) -> dict:
        raise UnknownCommand(f"{self.id}: unknown command {command!r}")

    def status_line(self, host) -> str:
        return ""

    def on_step(self, host) -> None:
        """Called by the runner loop after every snapshot refresh, rules
        paused or not, while the extension is on. Must not block: start slow
        work in the background."""
        return None

    def setting(self, state, key: str) -> Any:
        """The stored value, else the declared Field default."""
        value = state.ext_setting(self.id, key, _MISSING)
        if value is not _MISSING:
            return value
        field = self.field(key)
        # never share a mutable default
        return None if field is None else copy.deepcopy(field.default)

    def field(self, key: str) -> Field | None:
        """The declared setting called `key`, or None."""
        return next((f for f in self.settings if f.key == key), None)

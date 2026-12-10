"""What extensions get to work with: state, the snapshot and the controller."""

from dataclasses import dataclass
from typing import Any


@dataclass
class Host:
    client: Any
    state: Any
    snapshot: Any
    lock: Any
    registry: Any = None
    runner: Any = None
    engine: Any = None
    remote_blocked: Any = None  # RemoteBlockedCache: UniFi's blocked list

    @property
    def dry_run(self) -> bool:
        """The engine's mode, read live; no copy that could drift from it."""
        if self.engine is None:
            raise RuntimeError("Host has no engine, so no dry_run mode")
        return self.engine.dry_run

    def save(self) -> None:
        with self.lock:
            self.state.save()

    def mutate(self, fn):
        """Run fn and save, both under the lock; returns fn's result.

        For commands that change state: save() takes the lock itself and is
        not re-entrant, so a change and its save cannot be nested that way.
        """
        with self.lock:
            result = fn()
            self.state.save()
            return result

    def clients(self) -> list[dict]:
        """Snapshot rows, each annotated with the daemon's blocked flag."""
        return [
            {**row, "blocked": self.state.is_blocked(row.get("mac") or "")}
            for row in self.snapshot.rows()
        ]

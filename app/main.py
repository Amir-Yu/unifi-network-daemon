import os
import sys
import threading
from pathlib import Path

from app.unifi_client import UnifiClient, parse_verify
from app.state import State
from app.notifier import Notifier
from app.engine import Engine
from app.extensions.blocked import DEFAULT_TTL_DAYS
from app.extensions.registry import Registry
from app.core.host import Host
from app.core.remote_blocked import RemoteBlockedCache
from app.core.runner import Runner
from app.core.snapshot import ClientSnapshot
from app.extensions.self_hosted.fingerprint import Fingerprinter
from app.extensions.self_hosted.signatures import extended_ports, load_signatures
from app.service_probe import DEFAULT_PORTS, ServiceProber, speaks_tls

RULES_PATH = os.getenv("RULES_PATH", "rules.yml")
# UniFi's blocked list (stat/alluser type=blocked) is light: measured under a
# second. Refetch every 2 min, and right after a manual block or unblock.
REMOTE_BLOCKED_INTERVAL = 120
STATE_PATH = os.getenv("STATE_PATH", "state.json")


def _csv(value):
    return [x.strip().lower() for x in (value or "").split(",") if x.strip()]


def build_config(env):
    cfg = dict(env)
    cfg["named_lists"] = {"allowed_iphones": _csv(env.get("ALLOWED_IPHONES", ""))}
    return cfg


def build_engine(env):
    return _build(env)[0]


def _build(env):
    """Engine, the extension registry it runs, and the deps they were made with."""
    token = env.get("UNIFI_TOKEN")
    if not token:
        print("[CRITICAL] UNIFI_TOKEN environment variable is missing. Exiting.")
        sys.exit(1)

    client = UnifiClient(
        base_url=env.get("UNIFI_URL", "https://192.168.1.1:443"),
        token=token,
        site=env.get("UNIFI_SITE", "default"),
        verify=parse_verify(env.get("UNIFI_VERIFY_TLS")),
    )
    if client.verify is False:
        print(
            "[WARN] UNIFI_VERIFY_TLS is off: the controller's certificate is not "
            "checked, so its API key can be stolen by a LAN man-in-the-middle. "
            "Set UNIFI_VERIFY_TLS to the controller's certificate file."
        )
    state = State(env.get("STATE_PATH", STATE_PATH))
    notifier = Notifier(env.get("NOTIFY_WEBHOOK"))
    config = build_config(env)
    dry_run = env.get("DRY_RUN", "true").lower() != "false"
    state.seed_allowed(_csv(env.get("ALLOWED_IPHONES", "")))
    # Default for the Blocked extension's ttl_days; a UI-saved value wins.
    ttl = float(env.get("BLOCK_TTL_DAYS", DEFAULT_TTL_DAYS))
    ttl = int(ttl) if ttl.is_integer() else ttl
    # Built-in service table plus the owner's data/signatures.yml next to the
    # state file; its ports feed Web Ports' extended scan.
    import app.extensions.self_hosted as _sh

    state_dir = Path(env.get("STATE_PATH", STATE_PATH)).parent
    override = Path(env.get("SIGNATURES_PATH", state_dir / "signatures.yml"))
    signatures = load_signatures(Path(_sh.__file__).parent / "signatures.yml", override)
    ports = list(dict.fromkeys(DEFAULT_PORTS + extended_ports(signatures)))
    deps = {
        "signatures": signatures,
        "fingerprinter": Fingerprinter(signatures),
        "rules_path": env.get("RULES_PATH", RULES_PATH),
        "client": client,
        "prober": ServiceProber(extended_ports=ports, detect_tls=speaks_tls),
        "block_ttl_days": ttl,
        "notifier": notifier,  # for extensions that notify outside a tick
    }
    registry = Registry.discover(state, deps)
    engine = Engine(client, registry.enabled, state, notifier, config, dry_run=dry_run)
    return engine, registry, deps


def build_host(env):
    """Everything the web layer and the runner loop share."""
    engine, registry, _ = _build(env)
    state = engine.state
    state.save()
    lock = threading.Lock()
    snapshot = ClientSnapshot(engine.client.get_clients_checked)
    # First fetched >= 10 s after start (after the first stat/sta), never at
    # import or in the startup burst.
    remote = RemoteBlockedCache(
        engine.client.get_blocked_checked, min_interval=REMOTE_BLOCKED_INTERVAL
    )
    engine.remote_blocked = remote

    def tick(rows, fetch_ok):
        # The runner already holds the lock. Project iPhone Guard's allowed
        # list into named_lists so YAML rules can keep matching on
        # `mac_not_in: allowed_iphones`.
        engine.config = {
            **engine.config,
            "named_lists": {"allowed_iphones": state.get_allowed()},
        }
        return engine.tick(rows, fetch_ok)

    def on_step():
        # Every enabled extension, after each refresh; one failing hook does
        # not skip the others. A disabled extension is never called.
        for ext in registry.enabled():
            try:
                ext.on_step(host)
            except Exception as e:
                print(f"[ERROR] {ext.id} on_step failed: {e}")

    runner = Runner(
        snapshot,
        tick,
        lock,
        int(env.get("CHECK_INTERVAL", "60")),
        remote_blocked=remote,
        on_step=on_step,
    )
    host = Host(engine.client, state, snapshot, lock, registry, runner, engine, remote)
    return host


def main():
    interval = int(os.getenv("CHECK_INTERVAL", "60"))
    engine = build_engine(os.environ)
    engine.run(interval)


if __name__ == "__main__":
    main()

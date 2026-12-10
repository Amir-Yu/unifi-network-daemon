import pytest

from app.core.host import Host
from app.main import build_host

MAC = "de:ad:be:ef:00:11"


def _env(tmp_path, **extra):
    return {
        "UNIFI_TOKEN": "t",
        "STATE_PATH": str(tmp_path / "s.json"),
        "RULES_PATH": str(tmp_path / "none.yml"),
        **extra,
    }


def test_build_host_returns_host(tmp_path):
    host = build_host(_env(tmp_path, ALLOWED_IPHONES="AA:BB"))
    assert isinstance(host, Host)
    assert host.state.get_allowed() == ["aa:bb"]
    assert host.registry.get("clients") is not None
    assert host.runner.status()["running"] is False


def test_build_host_wires_the_remote_blocked_cache(tmp_path):
    host = build_host(_env(tmp_path))
    cache = host.remote_blocked
    assert cache is not None and cache.min_interval == 120
    assert host.runner.remote_blocked is cache
    assert host.engine.remote_blocked is cache
    assert cache.get() == ([], None)  # nothing fetched before the first step


def test_build_host_seeds_only_when_empty(tmp_path):
    env = _env(tmp_path, ALLOWED_IPHONES="AA:BB")
    host = build_host(env)
    host.mutate(lambda: host.state.set_allowed(["cc:dd"]))
    # rebuild: existing state should win over env seed
    assert build_host(env).state.get_allowed() == ["cc:dd"]


def _ttl(env):
    host = build_host(env)
    return host.registry.get("blocked").ttl_days(host.state)


def test_block_ttl_days_env_sets_the_extension_default(tmp_path):
    env = _env(tmp_path)
    assert _ttl(env) == 7
    assert _ttl({**env, "BLOCK_TTL_DAYS": "3"}) == 3
    assert _ttl({**env, "BLOCK_TTL_DAYS": "0"}) == 0


def test_saved_ttl_setting_overrides_env(tmp_path):
    from app.state import State

    path = str(tmp_path / "s.json")
    s = State(path)
    s.set_ext_setting("blocked", "ttl_days", 2)
    s.save()
    assert _ttl(_env(tmp_path, BLOCK_TTL_DAYS="9")) == 2


def test_legacy_ui_saved_ttl_is_migrated_once(tmp_path):
    import json

    from app.state import State

    p = tmp_path / "s.json"
    p.write_text(json.dumps({"settings": {"block_ttl_days": 2}}))
    assert _ttl(_env(tmp_path, BLOCK_TTL_DAYS="9")) == 2
    saved = json.loads(p.read_text())
    assert "block_ttl_days" not in saved["settings"]
    assert State(str(p)).ext_setting("blocked", "ttl_days") == 2


def _controller_returns(monkeypatch, rows):
    from app.unifi_client import UnifiClient

    monkeypatch.setattr(UnifiClient, "get_clients_checked", lambda self: (rows, True))
    # The runner's first step also fetches UniFi's blocked list.
    monkeypatch.setattr(UnifiClient, "get_blocked_checked", lambda self: ([], True))
    # ...and Controller Health's first poll (it is on by default).
    monkeypatch.setattr(UnifiClient, "get_devices_checked", lambda self: ([], True))
    monkeypatch.setattr(UnifiClient, "get_health_checked", lambda self: ([], True))


def _join(host):
    host.remote_blocked.join()
    host.registry.get("controller-health").monitor.join()


def _iphone_step(tmp_path, monkeypatch, allowed):
    _controller_returns(
        monkeypatch, [{"mac": MAC, "model": "iPhone", "os_name": "iOS"}]
    )
    host = build_host(_env(tmp_path))
    if allowed:
        host.state.set_allowed([MAC])
    host.runner.resume_rules()
    host.runner.step()
    _join(host)
    return [e["verb"] for e in host.state.log]


def test_runner_tick_blocks_unallowed_iphone(tmp_path, monkeypatch):
    assert "would_block" in _iphone_step(tmp_path, monkeypatch, allowed=False)


def test_runner_tick_uses_allowed_from_state(tmp_path, monkeypatch):
    assert "would_block" not in _iphone_step(tmp_path, monkeypatch, allowed=True)


def test_yaml_rules_still_see_the_allowed_list(tmp_path, monkeypatch):
    """`mac_not_in: allowed_iphones` reads iPhone Guard's saved list."""
    rules = tmp_path / "rules.yml"
    rules.write_text(
        "rules:\n"
        "  - name: guests\n"
        "    match: {mac_not_in: allowed_iphones}\n"
        "    do: kick\n"
    )
    _controller_returns(monkeypatch, [{"mac": "aa:bb"}, {"mac": "cc:dd"}])
    host = build_host(_env(tmp_path, RULES_PATH=str(rules)))
    host.state.set_allowed(["aa:bb"])
    host.state.set_ext_enabled("iphone-guard", False)
    host.runner.resume_rules()
    host.runner.step()
    _join(host)
    assert [(e["verb"], e["mac"]) for e in host.state.log] == [("would_kick", "cc:dd")]


@pytest.mark.parametrize("raw,expected", [("true", True), ("false", False)])
def test_host_dry_run_follows_the_engine(tmp_path, raw, expected):
    host = build_host(_env(tmp_path, DRY_RUN=raw))
    assert host.dry_run is expected
    host.engine.dry_run = not expected
    assert host.dry_run is (not expected)  # read live, never a copy

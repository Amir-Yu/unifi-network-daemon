from unittest.mock import MagicMock
from datetime import datetime
from app.engine import Engine, Notifier
from app.extensions.base import Extension
from app.rules import Action
from app.state import State


class StubExt(Extension):
    id = "stub"
    name = "Stub"

    def __init__(self, actions):
        self._actions = actions

    def tick(self, clients, ctx):
        return self._actions


def make_engine(actions, tmp_path, dry_run=False):
    client = MagicMock()
    client.get_clients.return_value = [{"mac": "aa:bb"}]
    client.block.return_value = True
    client.unblock.return_value = True
    state = State(str(tmp_path / "s.json"))
    notifier = MagicMock()
    exts = [StubExt(actions)]
    engine = Engine(client, lambda: exts, state, notifier,
                    config={}, dry_run=dry_run)
    return engine, client, state, notifier


def test_block_fires_once_and_dedups(tmp_path):
    engine, client, state, _ = make_engine([Action("block", "aa:bb")], tmp_path)
    engine.tick()
    assert client.block.call_count == 1
    assert state.is_blocked("aa:bb") is True
    engine.tick()   # second tick, already blocked
    assert client.block.call_count == 1   # not called again


def test_failed_block_does_not_mark_state_blocked(tmp_path):
    """A read-only API key returns False from block(); state must not lie."""
    engine, client, state, _ = make_engine([Action("block", "aa:bb")], tmp_path)
    client.block.return_value = False
    engine.tick()
    assert client.block.call_count == 1
    assert state.is_blocked("aa:bb") is False   # not recorded as blocked
    engine.tick()                               # must retry, not go silent
    assert client.block.call_count == 2


def test_failed_block_is_logged_as_block_failed(tmp_path):
    engine, client, state, _ = make_engine([Action("block", "aa:bb")], tmp_path)
    client.block.return_value = False
    log = engine.tick()
    assert log[0]["verb"] == "block_failed"


def test_failed_unblock_keeps_state_blocked(tmp_path):
    engine, client, state, _ = make_engine([Action("unblock", "aa:bb")], tmp_path)
    client.unblock.return_value = False
    state.mark_blocked("aa:bb", "stub")
    engine.tick()
    assert client.unblock.call_count == 1
    assert state.is_blocked("aa:bb") is True    # still blocked upstream
    log = engine.tick()
    assert client.unblock.call_count == 2       # retries
    assert log[0]["verb"] == "unblock_failed"


def test_unblock_skips_when_not_blocked(tmp_path):
    engine, client, state, _ = make_engine([Action("unblock", "aa:bb")], tmp_path)
    engine.tick()
    assert client.unblock.call_count == 0


def test_unblock_fires_when_blocked(tmp_path):
    engine, client, state, _ = make_engine([Action("unblock", "aa:bb")], tmp_path)
    state.mark_blocked("aa:bb", "stub")
    engine.tick()
    assert client.unblock.call_count == 1
    assert state.is_blocked("aa:bb") is False


def test_notify_dispatched(tmp_path):
    engine, client, state, notifier = make_engine(
        [Action("notify", "aa:bb", "hello")], tmp_path)
    engine.tick()
    notifier.send.assert_called_once_with("hello")


def test_dry_run_does_not_call_client_or_mutate_state(tmp_path):
    engine, client, state, _ = make_engine(
        [Action("block", "aa:bb")], tmp_path, dry_run=True)
    log = engine.tick()
    assert client.block.call_count == 0
    assert state.is_blocked("aa:bb") is False
    assert any(e["verb"] == "would_block" for e in log)


def test_engine_dry_run_never_expires(tmp_path):
    """The engine's own guard: even if an extension emits expire in dry run."""
    engine, client, state, _ = make_engine(
        [Action("expire", "a2:11:22:33:44:55", "old")], tmp_path, dry_run=True
    )
    client.forget = MagicMock(return_value=True)
    state.mark_blocked("a2:11:22:33:44:55", "manual")
    assert engine.tick() == []
    client.unblock.assert_not_called()
    client.forget.assert_not_called()
    assert state.is_blocked("a2:11:22:33:44:55")


def test_tick_returns_log_and_persists(tmp_path):
    engine, client, state, _ = make_engine([Action("block", "aa:bb")], tmp_path)
    log = engine.tick()
    assert log[-1]["verb"] == "block"
    reloaded = State(str(tmp_path / "s.json"))
    assert reloaded.is_blocked("aa:bb") is True


def test_report_logs_without_client_call(tmp_path):
    engine, client, state, notifier = make_engine(
        [Action("report", "aa:bb", "iphone_guard: unknown device seen")], tmp_path)
    log = engine.tick()
    assert client.block.call_count == 0
    assert client.unblock.call_count == 0
    notifier.send.assert_not_called()
    entry = log[-1]
    assert entry["verb"] == "report"
    assert entry["mac"] == "aa:bb"
    assert entry["message"] == "iphone_guard: unknown device seen"


def test_report_logs_even_in_dry_run(tmp_path):
    engine, client, state, _ = make_engine(
        [Action("report", "aa:bb", "seen")], tmp_path, dry_run=True)
    log = engine.tick()
    assert any(e["verb"] == "report" and e["message"] == "seen" for e in log)


def test_log_entry_stamped_with_rule_name(tmp_path):
    engine, _, _, _ = make_engine([Action("block", "aa:bb")], tmp_path)
    log = engine.tick()
    assert log[-1]["rule"] == "stub"
    assert log[-1]["ext"] == "stub"


def test_engine_skips_disabled_extension(tmp_path):
    from app.extensions.registry import Registry
    engine, client, state, notifier = make_engine(
        [Action("block", "aa:bb"), Action("notify", "aa:bb", "x")], tmp_path)
    registry = Registry(engine.extensions(), state)
    registry.set_enabled("stub", False)
    engine.extensions = registry.enabled   # what main wires in
    assert engine.tick() == []
    client.block.assert_not_called()
    notifier.send.assert_not_called()


def test_engine_stamps_ext_and_rule(tmp_path):
    from app.extensions.rules import RulesExtension
    from app.rules.yaml_rule import YamlRule
    engine, _, state, _ = make_engine([], tmp_path, dry_run=True)
    kids = RulesExtension([YamlRule(
        {"name": "kids", "match": {"mac": "aa:bb"}, "do": "block"})])
    engine.extensions = lambda: [kids]
    entry = engine.tick()[-1]
    assert {k: entry[k] for k in ("ext", "rule", "verb")} == \
        {"ext": "rules", "rule": "kids", "verb": "would_block"}
    assert state.log[-1] == entry


def test_context_carries_dry_run(tmp_path):
    seen = []

    class Spy(Extension):
        id = "spy"
        name = "Spy"

        def tick(self, clients, ctx):
            seen.append(ctx.dry_run)
            return []

    for dry in (True, False):
        engine, _, _, _ = make_engine([], tmp_path, dry_run=dry)
        engine.extensions = lambda: [Spy()]
        engine.tick()
    assert seen == [True, False]


def test_notifier_send_noop_without_url():
    Notifier(None).send("x")   # must not raise


# Expiry of blocks on randomized MACs: tests/test_ext_blocked.py


def test_tick_uses_given_clients_without_fetching(tmp_path):
    engine, client, _, _ = make_engine([], tmp_path)
    engine.tick([{"mac": "aa"}], True)
    client.get_clients_checked.assert_not_called()
    client.get_clients.assert_not_called()

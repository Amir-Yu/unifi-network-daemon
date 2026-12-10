# Extension-based UI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the dashboard as a set of switchable extensions behind one contract (each with its own tab), with a lookup-first Clients tab (search / sort / group / rename via UniFi), all UI state persisted on the server, and zero dashboard load on the UniFi controller.

**Architecture:** One background loop fetches `stat/sta` into a `ClientSnapshot`; the engine and every view read the snapshot, never the controller. Features become packages under `app/extensions/<name>/` implementing `Extension` (identity, settings fields, tab, client columns, row actions, badges, tick). The web layer is generic: routes, tab bar and settings are driven by the registry. Rendering stays server-side (Jinja + htmx); sort / group / filter are applied on the server from view state saved in `state.json`, so polling never resets them.

**Tech Stack:** Python 3.11, FastAPI, Jinja2 (`ChoiceLoader` + `PrefixLoader`), htmx 1.9 (CDN), pytest + FastAPI `TestClient`, `requests`.

**Spec:** `docs/superpowers/specs/2026-12-08-extension-ui-redesign-design.md` (read it alongside this plan; section refs like §7 point there).

## Global Constraints

- **Do not commit unless the user has explicitly said to commit in this run.** Never add a `Co-Authored-By` or any Claude attribution line. "Commit" steps below mean: stage and stop for the user if no go-ahead was given.
- No new runtime dependencies, no Node / build step. Image is built on the box from `app/` (Dockerfile copies `app` whole, so extension templates ship automatically).
- **File size:** every `app/**/*.py` and `app/**/*.html` ≤ 300 lines (aim ≤ 200). Enforced by `tests/test_file_sizes.py` from Task 1.
- **No controller reads from the web layer.** Only the runner loop (`stat/sta`) and the remote-blocked cache (Task 17) read from UniFi. Writes (block / unblock / kick / rename / forget) go direct.
- Never call the full `rest/user` list on any hot path (§7).
- Extension ids kebab-case (`iphone-guard`); display names Title Case (`iPhone Guard`); Python modules snake_case.
- All MACs lowercase everywhere.
- Mutating routes require HTTP Basic (`UI_PASSWORD`, `secrets.compare_digest`), as today; 503 when unset.
- Manual actions run for real regardless of `DRY_RUN`; `DRY_RUN` governs only the engine.
- Tests: local `.venv` is broken (wrong path). Recreate: `rm -rf .venv && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`. Run with `.venv/bin/pytest -q`.
- Existing `/api/*` routes and their JSON shapes stay (Dockerfile healthcheck uses `/api/engine/status`; README documents them).

## Review Focus

1. **Controller unreachable at startup** (snapshot never succeeded): Clients tab renders a "controller not responding" banner, not an empty table or 500; the engine does not log a mass disconnect. Tests in Task 2 and Task 11.
2. **Corrupt / stale saved UI state** (unknown sort column, `dir: "sideways"`, missing `ui` key, `collapsed` not a list): views fall back to defaults instead of erroring. Test in Task 9.
3. **Client rows with missing / odd fields** (no name+hostname, `ip: None`, `rx_bytes: None`, `oui: ""`, int `os_name`): display name, search, sort and grouping never raise; missing values sort last in both directions. Test in Task 10.
4. **Rename input** containing `<script>`, quotes or non-ASCII, or empty: rendered escaped; empty sends `""` (clears the UniFi name); a controller timeout returns an error and the UI keeps the typed text. Tests in Task 13.
5. **Saved view references a disabled or removed extension** (columns include `web` while Web Ports is off; a pin to a deleted YAML rule; group rules referencing nothing): page renders, the reference is silently skipped, re-enabling restores it. Tests in Task 11 and Task 17.

---

## Phase 1: Client snapshot (spec §1)

### Task 1: `ClientSnapshot` + file-size guard

**Files:**
- Create: `app/core/__init__.py`, `app/core/snapshot.py`
- Test: `tests/test_snapshot.py`, `tests/test_file_sizes.py`

**Interfaces:**
- Produces:
  - `ClientSnapshot(fetch: Callable[[], tuple[list[dict], bool]], clock: Callable[[], float] = time.monotonic, wall: Callable[[], datetime] = datetime.now, max_backoff: float = 300)`
  - `.refresh() -> bool` (True = fetch ok; on failure / exception keeps previous rows, increments failures; if a refresh is already in flight returns False immediately without fetching)
  - `.rows() -> list[dict]` (shallow copies of the rows)
  - `.status() -> dict` with keys `fetched_at: datetime | None` (last success), `ok: bool`, `failures: int`, `age_s: float | None`
  - `.next_delay(interval: float) -> float` = `interval` when failures == 0, else `min(interval * 2**failures, max_backoff)`
  - `.patch(mac: str, **fields) -> None` (update the matching row in place, MAC compared lowercase)

- [ ] **Step 1: Write the failing tests**

```python
def test_refresh_success_stores_rows_and_status():
    snap = ClientSnapshot(lambda: ([{"mac": "aa"}], True), wall=lambda: datetime(2026, 12, 8, 12))
    assert snap.refresh() is True
    assert snap.rows() == [{"mac": "aa"}]
    assert snap.status()["fetched_at"] == datetime(2026, 12, 8, 12)
    assert snap.status()["failures"] == 0

def test_failure_keeps_previous_rows_and_backs_off():
    results = iter([([{"mac": "aa"}], True), ([], False), ([], False)])
    snap = ClientSnapshot(lambda: next(results))
    snap.refresh(); snap.refresh(); snap.refresh()
    assert snap.rows() == [{"mac": "aa"}]
    assert snap.status() ["failures"] == 2 and snap.status()["ok"] is False
    assert snap.next_delay(30) == 120

def test_backoff_capped_and_reset():
    ...  # 5 failures at interval 30 -> 300 (cap); then a success -> next_delay(30) == 30

def test_fetch_exception_counts_as_failure(): ...  # fetch raises -> refresh() False, failures == 1

def test_refresh_is_single_flight():
    ...  # fetch blocks on a threading.Event; a second refresh() from another thread returns False and fetch was called once

def test_patch_updates_row_case_insensitive(): ...  # patch("AA", name="x") -> rows()[0]["name"] == "x"

def test_rows_returns_copies(): ...  # mutating rows()[0] does not change the next rows()
```

`tests/test_file_sizes.py`:

```python
def test_no_source_file_over_300_lines():
    root = Path(__file__).parent.parent / "app"
    too_big = [(p, n) for p in root.rglob("*") if p.suffix in (".py", ".html")
               for n in [len(p.read_text().splitlines())] if n > 300]
    assert too_big == []
```

- [ ] **Step 2: Run to verify they fail** — `.venv/bin/pytest tests/test_snapshot.py -q` → FAIL (`ModuleNotFoundError: app.core`). `tests/test_file_sizes.py` passes already.
- [ ] **Step 3: Implement `app/core/snapshot.py`** — `threading.Lock` for single flight (`acquire(blocking=False)`), separate lock guarding rows.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` → all PASS.
- [ ] **Step 5: Commit** — `feat: add ClientSnapshot with single-flight fetch and backoff`

### Task 2: Runner loop; engine and service read the snapshot

**Files:**
- Create: `app/core/runner.py`
- Modify: `app/engine.py` (`tick` signature), `app/service.py` (`clients`, `_watched_for`, `start/stop/restart/status`), `app/main.py` (`build_service` builds snapshot + runner), `app/web/app.py` (startup hook)
- Test: `tests/test_runner.py`, update `tests/test_service.py`, `tests/test_engine.py`

**Interfaces:**
- Consumes: `ClientSnapshot` (Task 1); `UnifiClient.get_clients_checked() -> (list, bool)` as the snapshot's `fetch`.
- Produces:
  - `Engine.tick(clients: list[dict] | None = None, fetch_ok: bool | None = None) -> list[dict]` — when `clients` is None it fetches as today (keeps existing tests valid).
  - `Runner(snapshot: ClientSnapshot, tick: Callable[[list[dict], bool], object], lock: threading.Lock, interval: float)`
    - `.step() -> float` (refresh snapshot; if rules active, call `tick(snapshot.rows(), ok)` under `lock`, catching and printing exceptions; return `snapshot.next_delay(interval)`)
    - `.start_loop() -> None` (idempotent daemon thread looping `step()` then `Event.wait(delay)`)
    - `.shutdown(timeout: float = 5.0) -> None`
    - `.resume_rules() -> bool` (False if already active), `.pause_rules() -> None`
    - `.status() -> dict` = `{"running": rules_active, "interval": interval, "fetching": loop_alive}`
  - `Service(..., snapshot: ClientSnapshot, runner: Runner)`; `Service.clients()` reads `snapshot.rows()`; `start/stop/restart` map to `resume_rules/pause_rules`; `status()` returns `runner.status()`.

- [ ] **Step 1: Write the failing tests**

```python
def test_step_refreshes_even_when_rules_paused():
    snap = ClientSnapshot(lambda: ([{"mac": "aa"}], True)); ticks = []
    r = Runner(snap, lambda rows, ok: ticks.append((rows, ok)), threading.Lock(), 30)
    r.step()
    assert snap.rows() == [{"mac": "aa"}] and ticks == []

def test_step_ticks_with_snapshot_rows_when_active():
    ...  # r.resume_rules(); r.step() -> ticks == [([{"mac": "aa"}], True)]

def test_step_passes_fetch_failure_to_tick():
    ...  # fetch -> ([], False) -> tick called with ok False

def test_step_returns_backoff_delay(): ...  # failing fetch twice -> second step() returns 120 for interval 30

def test_tick_exception_does_not_kill_step(): ...  # tick raises -> step() still returns a delay

def test_status_reports_rules_state():
    ...  # status()["running"] False before resume_rules(), True after; resume_rules() twice -> second returns False
```

In `tests/test_service.py`: change `build()` to construct a snapshot + runner; `test_clients_injects_blocked_flag` now calls `snap.refresh()` first. Add:

```python
def test_clients_does_not_call_controller(tmp_path):
    svc, client, _ = build(tmp_path)
    svc.snapshot.refresh(); client.get_clients_checked.reset_mock()
    svc.clients(); svc.rule_detail("iphone_guard")
    client.get_clients_checked.assert_not_called(); client.get_clients.assert_not_called()

def test_startup_with_controller_down_renders_empty_not_crash(tmp_path):
    ...  # fetch -> ([], False) only: svc.clients() == [], svc.snapshot.status()["fetched_at"] is None
```

In `tests/test_engine.py`: `test_tick_uses_given_clients_without_fetching` — `engine.tick([{"mac": "aa"}], True)` → `client.get_clients_checked` not called.

- [ ] **Step 2: Run** `.venv/bin/pytest -q` → new tests FAIL.
- [ ] **Step 3: Implement** `app/core/runner.py`; `Engine.tick` accepts `clients`; `Service` gets `snapshot`/`runner` and drops its own thread; `build_service` creates `ClientSnapshot(client.get_clients_checked)` and `Runner(snapshot, engine.tick, lock, interval)` (interval from `CHECK_INTERVAL`); `create_app` startup calls `runner.start_loop()` always and `svc.start(interval)` only when `autostart`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` → all PASS.
- [ ] **Step 5: Commit** — `feat: one fetch loop feeds a shared client snapshot; Stop pauses rules only`

**Phase checkpoint:** shippable. The dashboard stops calling `stat/sta` (biggest load cut).

---

## Phase 2: Extension contract (spec §2, §3, §10, naming)

### Task 3: Extension base, registry, Host, state migration

**Files:**
- Create: `app/extensions/__init__.py`, `app/extensions/base.py`, `app/extensions/registry.py`, `app/core/host.py`, `app/state_migrate.py`
- Modify: `app/state.py` (new `extensions`, `ui` keys; aliases)
- Test: `tests/test_extension_base.py`, `tests/test_registry.py`, `tests/test_state_migrate.py`

**Interfaces:**
- Produces (`app/extensions/base.py`):
  - `@dataclass(frozen=True) Field(key: str, type: Literal["mac_list","number","text","bool"], label: str, help: str = "", default: Any = None, min: float | None = None)` with `.coerce(value) -> Any` (raises `ValueError`): `mac_list` accepts list or comma string → stripped, lowercased, de-duplicated, empties dropped; `number` → int if whole else float, NaN / below `min` rejected; `bool` accepts bool / "true"/"false"; `text` → `str(value).strip()`.
  - `@dataclass(frozen=True) Column(key: str, label: str, template: str, sort_key: Callable[[dict], Any] | None = None)` — `template` is a Jinja name rendered with `c` (client row) and `host`.
  - `@dataclass(frozen=True) RowAction(label: str, command: str, confirm: str | None = None)`
  - `class UnknownCommand(Exception)`
  - `class Extension` with class attrs `id: str`, `name: str`, `description: str = ""`, `core: bool = False`, `order: int = 100`, `settings: list[Field] = []`, `tab_template: str | None = None`, `template_dir: Path | None = None` (set by registry); methods with defaults: `tab_context(host, args: dict) -> dict` → `{}`, `client_columns(host) -> list[Column]` → `[]`, `row_actions(host, client: dict) -> list[RowAction]` → `[]`, `badges(host, client: dict) -> list[str]` → `[]`, `tick(clients: list[dict], ctx: Context) -> list[Action]` → `[]`, `watches(ctx) -> list[str]` → `[]`, `handle(host, command: str, payload: dict) -> dict` → raises `UnknownCommand`, `status_line(host) -> str` → `""`, `setting(state, key) -> Any` (stored value else the Field default).
- Produces (`registry.py`): `Registry(extensions: list[Extension], state: State)`; `Registry.discover(state, deps: dict, package: str = "app.extensions") -> Registry` (imports each subpackage not starting with `_`; calls its module-level `make(deps: dict) -> Extension`; sets `template_dir = <pkg>/templates`); `.all()` sorted by `(order, name)`; `.enabled()`; `.get(ext_id) -> Extension | None`; `.is_enabled(ext_id) -> bool` (core always True); `.set_enabled(ext_id, on: bool)` (raises `ValueError` for core or unknown id).
- Produces (`State`): `.extensions: dict`, `.ui: dict` (both persisted); `ext_enabled(ext_id, default=True) -> bool`, `set_ext_enabled(ext_id, on)`, `ext_setting(ext_id, key, default=None)`, `set_ext_setting(ext_id, key, value)`. `get_allowed/set_allowed/seed_allowed` now read/write `ext_setting("iphone-guard", "allowed_iphones")`.
- Produces (`app/state_migrate.py`): `migrate(data: dict) -> dict` (pure, idempotent), applied in `State.__init__` before loading.
- Produces (`app/core/host.py`): `@dataclass Host(client, state, snapshot, lock, registry=None, runner=None)`; `.save() -> None` (under `lock`); `.clients() -> list[dict]` (snapshot rows + `"blocked": state.is_blocked(mac)`).
- `app/rules/__init__.py`: `Action` gains `ext: str | None = None`; `Context` gains `dry_run: bool = False`.

- [ ] **Step 1: Write the failing tests**

```python
def test_field_mac_list_coerces():
    f = Field("m", "mac_list", "M")
    assert f.coerce(" AA:BB , cc:dd,aa:bb,") == ["aa:bb", "cc:dd"]

def test_field_number_rejects_below_min_and_nan():
    f = Field("t", "number", "T", min=0)
    assert f.coerce("7") == 7 and f.coerce("1.5") == 1.5
    for bad in ("-1", "nan", "x", None): pytest.raises(ValueError, f.coerce, bad)

def test_setting_falls_back_to_field_default(tmp_path): ...

def test_registry_core_always_enabled_and_locked(tmp_path):
    reg = Registry([CoreFake(), PlainFake()], State(str(tmp_path / "s.json")))
    reg.state.set_ext_enabled("core-fake", False)
    assert reg.is_enabled("core-fake")
    pytest.raises(ValueError, reg.set_enabled, "core-fake", False)

def test_registry_disabled_extension_not_in_enabled(tmp_path): ...
def test_registry_orders_by_order_then_name(tmp_path): ...
def test_discover_loads_make_and_sets_template_dir(tmp_path):
    ...  # point discover at a tmp package fixture `tests/fake_exts/alpha/__init__.py` defining make(deps)

def test_migrate_moves_iphone_guard_params_and_flag():
    data = {"rule_params": {"iphone_guard": {"allowed_iphones": ["aa"]}},
            "rule_flags": {"iphone_guard": False, "kids": True},
            "settings": {"block_ttl_days": 3},
            "log": [{"rule": "iphone_guard"}, {"rule": "expiry"}, {"rule": "manual"}, {"rule": "kids"}]}
    out = migrate(data)
    assert out["extensions"]["iphone-guard"] == {"enabled": False, "settings": {"allowed_iphones": ["aa"]}}
    assert out["extensions"]["blocked"]["settings"]["ttl_days"] == 3
    assert out["rule_flags"] == {"kids": True}
    assert [e["ext"] for e in out["log"]] == ["iphone-guard", "blocked", "blocked", "rules"]
    assert out["log"][0]["rule"] == "iphone-guard"

def test_migrate_is_idempotent(): ...  # migrate(migrate(d)) == migrate(d)
def test_state_roundtrip_keeps_extensions_and_ui(tmp_path): ...
def test_get_allowed_reads_extension_setting(tmp_path): ...
```

- [ ] **Step 2: Run** → FAIL (missing modules).
- [ ] **Step 3: Implement** the files above. Keep `state.py` ≤ 200 lines by putting all legacy handling (including the existing `named_lists.allowed_iphones` migration) in `state_migrate.py`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` → all PASS (existing tests still pass via aliases).
- [ ] **Step 5: Commit** — `feat: add extension contract, registry and state migration`

### Task 4: Engine runs extensions; port iPhone Guard and YAML rules

**Files:**
- Create: `app/extensions/iphone_guard/{__init__.py, extension.py, templates/tab.html}`, `app/extensions/rules/{__init__.py, extension.py, templates/tab.html}`
- Modify: `app/engine.py`, `app/service.py` (rules/rule_detail read from registry), `app/main.py`
- Delete: `app/rules/code/` (logic moves), `app/rules/loader.py` `load_code_rules` (keep `load_yaml_rules`)
- Test: `tests/test_ext_iphone_guard.py` (port `tests/test_iphone_guard.py`), `tests/test_ext_rules.py`, update `tests/test_engine.py`, `tests/test_presence.py`, `tests/test_loader.py`

**Interfaces:**
- Consumes: `Extension`, `Registry`, `Context.dry_run`, `Action.ext` (Task 3).
- Produces:
  - `Engine(client, extensions: Callable[[], list[Extension]], state, notifier, config, dry_run=True, block_ttl_days=..., max_expire_per_tick=...)` — `_gather` iterates `extensions()`, calls `ext.tick(clients, ctx)`, stamps `a.ext = ext.id` and `a.rule = a.rule or ext.id`; log entries gain `"ext"`. Presence uses `ext.watches(ctx)`, keyed by `ext.id`.
  - `IphoneGuardExtension`: `id="iphone-guard"`, `name="iPhone Guard"`, `order=40`, settings `[Field("allowed_iphones","mac_list","Allowed iPhones","MACs exempt from this guard.")]`; `tick` = today's `evaluate` reading the setting via `ctx.state`; `watches` = allowed list; row action `RowAction("Allow", "allow")` for clients where `is_iphone(c)` and MAC not allowed; badge `"allowed iPhone"` for allowed MACs; `handle("allow", {"mac"})` appends to the setting and saves; `status_line` → `"{n} iPhones allowed"`.
  - `RulesExtension`: `id="rules"`, `name="Rules"`, `order=30`; built by `make(deps)` from `load_yaml_rules(deps["rules_path"])`; `tick` runs each YAML rule whose `state.rule_enabled(name)` is True, emitting actions with `rule=<yaml name>`; `.yaml_rules -> list[YamlRule]`; `handle("toggle", {"name", "enabled"})`; `status_line` → `"{n} rules"`. Tab (basic for now): one row per rule with switch + existing spec/log detail; Task 18 upgrades it.
- `deps` keys used by all `make()` functions: `"rules_path": str`, `"client": UnifiClient`, `"prober": ServiceProber | None`, `"block_ttl_days": float`.

- [ ] **Step 1: Write the failing tests** — port every case of `tests/test_iphone_guard.py` to call `IphoneGuardExtension().tick(clients, ctx)` with the allowed list stored via `ctx.state.set_ext_setting(...)`. New:

```python
def test_engine_skips_disabled_extension(tmp_path): ...  # extensions() returns [] -> no actions
def test_engine_stamps_ext_and_rule(tmp_path):
    ...  # rules ext yaml rule "kids" blocks -> log entry {"ext": "rules", "rule": "kids", "verb": "would_block"}
def test_rules_ext_respects_per_rule_flag(tmp_path): ...  # state.set_rule_enabled("kids", False) -> no actions
def test_iphone_guard_allow_command_adds_mac(tmp_path): ...
def test_iphone_guard_row_action_only_for_unallowed_iphones(tmp_path): ...
def test_presence_keyed_by_extension_id(tmp_path): ...  # present["iphone-guard"]
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `main.build_service` creates the `Registry` via `discover(state, deps)` and passes `registry.enabled` to `Engine`. Expiry stays in the engine until Task 6.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` → all PASS.
- [ ] **Step 5: Commit** — `refactor: run iPhone Guard and YAML rules as extensions`

### Task 5: Web Ports extension

**Files:**
- Create: `app/extensions/web_ports/{__init__.py, extension.py, templates/col_web.html, templates/col_ip.html}`
- Modify: `app/service.py` (drop prober injection in `clients()`)
- Test: `tests/test_ext_web_ports.py` (keep `tests/test_service_probe.py` as is)

**Interfaces:**
- Produces: `WebPortsExtension` `id="web-ports"`, `name="Web Ports"`, `order=50`, description "Finds web UIs on devices"; `client_columns(host)` → `[Column("web", "Web", "web-ports/col_web.html")]`; `services(client) -> list[dict]` (calls `prober.lookup(ip)`; returns `[]` when disabled); the Clients tab (Task 12) renders the IP cell via `web-ports/col_ip.html` (IP as link to first service) only when this extension is enabled.

- [ ] **Step 1: Tests** — `test_column_declared`, `test_services_uses_prober_lookup`, `test_disabled_extension_never_probes` (registry disables it → host code path calls no `lookup`; assert via MagicMock prober `lookup.assert_not_called()`).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `refactor: move web-port prober into the Web Ports extension`

### Task 6: Blocked extension (manual block/unblock, expiry)

**Files:**
- Create: `app/extensions/blocked/{__init__.py, extension.py, templates/tab.html, templates/col_blocked.html}`
- Modify: `app/engine.py` (remove `_expire_blocks`, add `expire` verb), `app/service.py` (`manual`, `blocked`, TTL delegate to the extension)
- Test: `tests/test_ext_blocked.py` (move expiry cases out of `tests/test_engine.py`)

**Interfaces:**
- Produces: `BlockedExtension` `id="blocked"`, `name="Blocked"`, `core=True`, `order=20`; settings `[Field("ttl_days","number","Forget blocks on randomized MACs after (days)", default=deps["block_ttl_days"], min=0)]`; `tick` returns `Action("expire", mac, "block on randomized MAC expired (blocked YYYY-MM-DD)")` for due randomized MACs, oldest first, max 10, and `[]` when `ctx.dry_run` or ttl is 0; `handle("block"|"unblock", {"mac"})` performs the manual action (logs `manual_block`/`manual_unblock` with `ext="blocked"`); `client_columns` → Blocked/Expires; row actions Block or Unblock depending on state; `rows(host) -> list[dict]` (today's `Service.blocked()` shape); `status_line` → `"{n} blocked"`.
- Engine handles `Action("expire", mac, msg)`: unblock → `state.mark_unblocked` → `client.forget(mac)` unless online, with today's verbs and messages (`expire_unblock`, `expire_unblock_failed`, `"; client forgotten"`, `"; online, not forgotten"`, `"; forget failed"`).
- Kick stays a Clients action (Task 12) via `ClientsExtension.handle("kick")`.

- [ ] **Step 1: Tests** — move all expiry tests (including the `forget-sta` cases from commit 2af348c) to call `BlockedExtension.tick` + engine; add `test_expiry_off_in_dry_run`, `test_ttl_setting_rejects_negative`, `test_manual_block_logs_ext_blocked`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5: Commit** — `refactor: move blocking and expiry into the core Blocked extension`

### Task 7: Generic web layer + API compatibility

**Files:**
- Create: `app/web/auth.py` (`require_auth`), `app/web/templating.py`, `app/web/routes_ext.py`, `app/web/api_compat.py`, `app/extensions/clients/{__init__.py, extension.py, templates/tab.html}` (minimal: today's table, ported), `app/web/templates/partials/tabbar.html`
- Modify: `app/web/app.py` (only wiring, < 80 lines), `app/web/templates/dashboard.html`, `app/main.py` (`build_host(env) -> Host` replaces `build_service`)
- Delete: `app/service.py` (its remaining helpers move to the extensions / `api_compat`), old `app/web/templates/partials/{clients,rule_detail,rules,allowed,blocked,engine}.html`
- Test: `tests/test_web_ext_routes.py` (against fake extensions), rewrite fixtures in `tests/test_web_api.py` and `tests/test_web_ui.py` to build a real `Host` with a `MagicMock` UnifiClient and a pre-filled snapshot

**Interfaces:**
- Consumes: `Host`, `Registry`, all extensions so far.
- Produces:
  - `make_templates(registry) -> Jinja2Templates` — `ChoiceLoader([FileSystemLoader(app/web/templates), PrefixLoader({ext.id: FileSystemLoader(ext.template_dir)})])`, so extension templates are `"<ext-id>/<file>.html"`.
  - Routes (all GET partials and mutations behind `require_auth`):
    - `GET /x/{ext}/tab` → renders `ext.tab_template` with `ext.tab_context(host, dict(request.query_params))`, `ext`, `host`; 404 for unknown or disabled.
    - `POST /x/{ext}/cmd/{command}` (JSON body) → `ext.handle(...)` → JSON; `UnknownCommand` → 404; `ValueError` → 400 `{"detail": str}`.
    - `PUT /x/{ext}/settings` `{key, value}` → `Field.coerce` then `state.set_ext_setting`; 400 on `ValueError`, 404 on unknown key.
    - `PUT /ext/{ext}/enabled` `{enabled: bool}` → `registry.set_enabled`; 400 for core.
  - `api_compat.register(app, host)` keeps every existing `/api/*` route and JSON shape listed in the README (`/api/rules` maps to the Rules extension's YAML rules plus `iphone-guard`; `PATCH /api/rules/iphone_guard` toggles the extension).
  - Tab bar = `registry.enabled()` with `tab_template` (order) + Activity + ⚙ Settings; tab `data-tab` = extension id.
  - Per-extension CSS: if `<pkg>/static/ext.css` exists it is mounted at `/static/x/{ext}/ext.css` and linked from `base.html` while the extension is enabled.

- [ ] **Step 1: Tests**

```python
def test_tab_route_renders_extension_template(client): ...  # fake ext "alpha" with templates/tab.html containing "ALPHA-TAB"
def test_tab_route_404_when_disabled(client): ...
def test_cmd_route_maps_errors(client): ...  # UnknownCommand -> 404, ValueError -> 400
def test_settings_route_coerces_and_saves(client): ...
def test_core_extension_cannot_be_disabled(client): ...  # PUT /ext/blocked/enabled -> 400
def test_mutations_require_auth(client): ...  # each new mutating route -> 401 without auth
def test_tabbar_lists_enabled_extensions_in_order(client): ...  # "Clients" before "Blocked" before "Rules"; disabled one absent
```
Keep every existing assertion in `tests/test_web_api.py` (same paths, same JSON).

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `.venv/bin/pytest -q` → PASS, including `tests/test_file_sizes.py`.
- [ ] **Step 5: Commit** — `refactor: registry-driven web layer; keep /api/* as a compatibility module`

### Task 8: Global Settings tab + log wording

**Files:**
- Create: `app/web/labels.py`, `app/web/templates/partials/settings.html` (rewrite)
- Test: `tests/test_labels.py`, `tests/test_web_settings.py`

**Interfaces:**
- Produces: `verb_label(verb: str, ext_name: str) -> str` with exactly this map (others → `verb.replace("_", " ").capitalize()`):

| verb | label |
|---|---|
| block / unblock / kick / report / notify | Blocked / Unblocked / Kicked / Reported / Notified by {ext} |
| would_block / would_unblock / would_kick | Would block / Would unblock / Would kick (dry run) |
| block_failed / unblock_failed / kick_failed | Block / Unblock / Kick failed |
| connected / disconnected | Joined the network / Left the network |
| expire_unblock / expire_unblock_failed | Block expired / Block expiry failed |
| manual_block / manual_unblock / manual_kick | Blocked / Unblocked / Kicked manually |
| released | Unblocked in UniFi (released manually) |

  - `GET /partials/settings` renders: **Extensions** table (switch, name, `core 🔒` for core, description, `status_line`), **Engine** (Running/Stopped, interval, `DRY RUN` / `LIVE` read-only, Start/Stop/Restart), **Controller** (last successful fetch time, consecutive failures, next retry delay from `snapshot.status()` / `next_delay`).
  - Settings fields of each extension render on that extension's own tab via a shared macro `app/web/templates/macros/fields.html: render_fields(ext, values)`.

- [ ] **Step 1: Tests** — `test_verb_labels` (table-driven, every row above), `test_settings_lists_extensions_with_core_lock`, `test_settings_shows_controller_failures` (snapshot with 2 failures → "2" and "retry in 2 min").
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat: Global Settings with extension switches; human log wording`

**Phase checkpoint:** shippable. Same features, new structure, extension switches work.

---

## Phase 3: Persisted UI state + Clients tab (spec §4, §11)

### Task 9: UI state store, routes, dashboard script

**Files:**
- Create: `app/core/ui_state.py`, `app/web/routes_ui.py`, `app/web/static/dashboard.js` (move the inline script out of `dashboard.html`)
- Test: `tests/test_ui_state.py`, `tests/test_web_ui_state.py`

**Interfaces:**
- Produces:
  - `VIEW_DEFAULTS = {"clients": {"sort": "name", "dir": "asc", "group_by": "none", "filter": "", "collapsed": [], "columns": None, "show_offline": False}, "rules": {"sort": "name", "dir": "asc", "group_by": "prefix", "collapsed": []}, "blocked": {"sort": "since", "dir": "desc"}, "activity": {"ext": "", "device": ""}}` (`columns: None` = all available).
  - `UiState(state: State)`: `.view(name) -> dict` (defaults merged; any value of the wrong type or `dir` not in asc/desc replaced by its default; unknown view → `KeyError`); `.update_view(name, patch: dict) -> dict` (ignores unknown keys, rejects wrong types with `ValueError`, saves); `.active_tab() -> str` / `.set_active_tab(tab: str)`; `.pins() -> list[str]` / `.toggle_pin(ref: str) -> bool` (True = now pinned); `.group_rules() -> list[dict]` / `.set_group_rules(rules: list[dict])`.
  - Routes: `PUT /ui/view/{view}` (JSON patch → view), `PUT /ui/tab` `{tab}`, `POST /ui/pins` `{ref}` → `{pinned: bool}`. All auth-protected.
  - `dashboard.js`: initial tab = server `active_tab` unless URL has `#hash`; tab click sets hash and `PUT /ui/tab`; poll condition = panel active `&& !document.hidden && !isEditing() && !document.querySelector('.htmx-request')`; Clients panel polls every 10s.

- [ ] **Step 1: Tests** (Review Focus 2):

```python
def test_view_defaults_when_missing(tmp_path): ...  # fresh state -> view("clients") == VIEW_DEFAULTS["clients"]
def test_view_repairs_corrupt_values(tmp_path):
    st = State(...); st.ui = {"views": {"clients": {"dir": "sideways", "collapsed": "x", "sort": 5}}}
    v = UiState(st).view("clients")
    assert v["dir"] == "asc" and v["collapsed"] == [] and v["sort"] == "name"
def test_update_view_persists_across_reload(tmp_path): ...  # update, new State(path) -> same values
def test_update_view_ignores_unknown_keys_and_rejects_bad_types(tmp_path): ...
def test_toggle_pin(tmp_path): ...
def test_routes_require_auth_and_roundtrip(client): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat: persist UI view state on the server`

### Task 10: Clients view model (pure functions)

**Files:**
- Create: `app/extensions/clients/view.py`
- Test: `tests/test_clients_view.py`

**Interfaces:**
- Produces:
  - `display_name(c: dict) -> tuple[str, bool]` — `(name, True)` if UniFi `name` is non-empty, else first of `hostname`, `oui`, `mac` with `False`.
  - `fmt_bytes(n: int | None) -> str` — base 1024, one decimal above B: `None → ""`, `0 → "0 B"`, `1536 → "1.5 KB"`, `9_000_000_000 → "8.4 GB"`.
  - `signal_label(dbm: int | None) -> str` — `None → ""`; `≥ -60` "Strong", `≥ -70` "Good", `≥ -80` "Fair", else "Weak"; returned as `"Good (-65 dBm)"`.
  - `ip_key(ip: str | None) -> tuple` — numeric octets; non-IPv4 / None sorts after all IPs.
  - `CORE_COLUMNS: dict[str, Column]` for `name`, `ip`, `mac`, `network`, `traffic` (rx+tx), `signal`, each with a `sort_key`.
  - `search(rows, text) -> list[dict]` — case-insensitive substring over name, hostname, ip, mac, oui.
  - `sort_rows(rows, key: Callable, desc: bool) -> list[dict]` — rows whose key is None / "" always last in both directions.
  - `@dataclass Group(name: str, rows: list[dict])`; `group_rows(rows, mode: str, group_rules: list[dict]) -> list[Group]` — `none` → `[Group("All", rows)]`; `network` → by network name, `"No network"` last; `status` → `Online`, `Blocked`; `group_rules` → via `groups.match_group` (Task 12; until then treat as `none`), rule order then `Other` last. Empty groups omitted.

- [ ] **Step 1: Tests** — every value pinned above, plus Review Focus 3:

```python
ODD = [{"mac": "aa"}, {"mac": "bb", "ip": None, "rx_bytes": None, "oui": "", "os_name": 7},
       {"mac": "cc", "ip": "192.168.0.10", "name": "Z"}, {"mac": "dd", "ip": "192.168.0.9", "hostname": "a"}]
def test_odd_rows_never_raise():
    for col in CORE_COLUMNS.values():
        for desc in (False, True):
            sort_rows(ODD, col.sort_key, desc)
    search(ODD, "x"); group_rows(ODD, "network", []); group_rows(ODD, "status", [])
def test_ip_sorts_numerically_missing_last():
    assert [r["mac"] for r in sort_rows(ODD, CORE_COLUMNS["ip"].sort_key, False)][:2] == ["dd", "cc"]
    assert [r["mac"] for r in sort_rows(ODD, CORE_COLUMNS["ip"].sort_key, True)][:2] == ["cc", "dd"]
def test_display_name_fallback_chain(): ...
def test_search_matches_mac_ip_vendor_case_insensitive(): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat: clients view model (display name, formatting, search, sort, group)`

### Task 11: Shared table macros + Clients tab

**Files:**
- Create: `app/web/templates/macros/table.html` (`sort_header(view, col, state)`, `group_header(view, group, collapsed)`, `empty_state(text)`, `stale_banner(status)`), `app/extensions/clients/templates/{tab.html, row.html, toolbar.html}`
- Modify: `app/extensions/clients/extension.py` (`tab_context`, `handle("kick")`), `app/web/static/style.css`
- Test: `tests/test_clients_tab.py`

**Interfaces:**
- Consumes: `UiState` (Task 9), `view.py` (Task 10), `Extension.client_columns/row_actions/badges` from every enabled extension.
- Produces: `ClientsExtension` `id="clients"`, `name="Clients"`, `core=True`, `order=10`. `tab_context(host, args)` returns `{"groups", "columns", "view", "status", "collapsed"}` where columns = core + extension columns, filtered by `view["columns"]` with unknown keys skipped; `view["sort"]` not among available columns falls back to `name`.
  - Header click → `hx-put="/ui/view/clients"` `{sort, dir}` then reload panel; search input `hx-trigger="keyup changed delay:300ms"` → `{filter}`; group-by select → `{group_by}`; group header toggles membership in `collapsed`; column picker checkboxes → `{columns}`.
  - Name cell: dimmed + ✎ when `display_name(...)[1]` is False; badges as chips. IP and MAC cells have a copy button (`navigator.clipboard.writeText`). Row actions render as `hx-post="/x/{ext}/cmd/{command}"` with `{"mac": ...}`, then reload the panel.
  - Stale banner when `status["failures"] > 0`: `Data from {age} ago, controller not responding` (or `Waiting for first data from the controller` when `fetched_at` is None).

- [ ] **Step 1: Tests** (Review Focus 1 and 5):

```python
def test_rows_rendered_in_saved_sort_order(client): ...   # save sort=ip desc -> 192.168.0.10 before 192.168.0.9 in HTML
def test_filter_applied_from_saved_view(client): ...
def test_group_by_network_renders_group_headers_with_counts(client): ...
def test_collapsed_group_hides_rows(client): ...
def test_web_column_absent_when_web_ports_disabled_even_if_saved(client):
    ...  # save columns=["name","ip","web"]; disable web-ports -> 200, no "Web" header; re-enable -> header back
def test_unknown_saved_sort_falls_back_to_name(client): ...
def test_banner_when_controller_never_answered(client): ...  # snapshot never ok -> 200 + "Waiting for first data"
def test_banner_when_stale(client): ...
def test_row_actions_from_extensions_rendered(client): ...  # "Allow" on an unallowed iPhone row, "Block" on others
def test_kick_command(client): ...  # POST /x/clients/cmd/kick {"mac"} -> client.kick called, logged manual_kick
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5: Commit** — `feat: lookup-first Clients tab with saved search, sort, groups and columns`

**Phase checkpoint:** shippable.

---

## Phase 4: Group rules (spec §5)

### Task 12: Group rules, suggestions, Groups panel

**Files:**
- Create: `app/extensions/clients/groups.py`, `app/extensions/clients/templates/groups_panel.html`
- Modify: `app/extensions/clients/view.py` (`group_rules` mode), `app/extensions/clients/extension.py` (commands)
- Test: `tests/test_clients_groups.py`

**Interfaces:**
- Produces:
  - `match_group(client: dict, rules: list[dict]) -> str | None` — rule = `{"name": str, "prefixes": list[str], "vendors": list[str]}`; matches if display name **or** hostname casefold-starts-with any prefix, or `oui` casefold-contains any vendor; first matching rule wins.
  - `suggest_prefixes(clients: list[dict], rules: list[dict], min_count: int = 2, min_len: int = 3, limit: int = 8) -> list[tuple[str, int]]`
  - Clients commands: `group_add {name, prefixes, vendors}` (name unique, non-empty; at least one prefix or vendor), `group_delete {name}`, `group_move {name, to: int}`. All persist via `UiState.set_group_rules`.
  - Groups panel (collapsible, on the Clients tab): rule list with up/down/delete, add form, and suggestion chips "＋ shelly (13)" that post `group_add` with `name` = capitalized prefix.

Suggestion algorithm (not determined by the tests alone):

```
for each client not matched by any rule:
    token = leading run of [a-z0-9] of casefold(display name if real else hostname)   # "shellyplus1pm-7c87…" -> "shellyplus1pm"
    for k in min_len..len(token): count the client under token[:k]  (distinct clients)
candidates sorted by (-count, -len(prefix))
accept a candidate if count >= min_count and no accepted prefix is a prefix of it (or vice versa)
return first `limit` accepted as (prefix, count)
```

- [ ] **Step 1: Tests** using the live-data hostnames from spec §5:

```python
LIVE = [{"hostname": h} for h in ["shellyplus1pm-7c87ce000001", "shellyplus1pm-b8d61a000002", "shelly_rgbw2",
        "shellyswitch25-349454000003", "shellyem3-349454000004"]] + \
       [{"name": "Reolink RLC 1 Cam", "hostname": "ReolinkFD1"}, {"name": "Reolink RLC 2 Cam", "hostname": "ReolinkFD2"},
        {"name": "Video Doorbell PoE", "oui": "Reolink Innovation Limited"},
        {"hostname": "S2PMG3-Kitchen"}, {"hostname": "S2PMG3-Dining-room"}, {"name": "Shield TV"}]
def test_suggests_brand_families_not_models():
    assert suggest_prefixes(LIVE, []) [:3] == [("shelly", 5), ("reolink", 2), ("s2pmg3", 2)]
def test_vendor_rule_catches_doorbell():
    rules = [{"name": "Reolink", "prefixes": ["reolink"], "vendors": ["Reolink"]}]
    assert match_group(LIVE[7], rules) == "Reolink"
def test_first_rule_wins(): ...
def test_grouped_clients_not_suggested_again(): ...
def test_group_by_rules_puts_unmatched_in_other_last(): ...
def test_group_add_validates(client): ...  # empty name / duplicate / no prefix+vendor -> 400
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat: group devices by name-prefix / vendor rules with suggestions`

---

## Phase 5: Rename via UniFi (spec §6)

### Task 13: Rename writes to UniFi

**Files:**
- Modify: `app/unifi_client.py` (`rename`), `app/extensions/clients/extension.py` (`handle("rename")`), `app/extensions/clients/templates/row.html`
- Test: `tests/test_unifi_client.py`, `tests/test_clients_rename.py`

**Interfaces:**
- Produces:
  - `UnifiClient.rename(user_id: str, name: str) -> bool` — `PUT {base}/proxy/network/api/s/{site}/rest/user/{user_id}` with JSON `{"name": name}`, `timeout=30`; True only on HTTP 200; exceptions → False (printed).
  - `ClientsExtension.handle("rename", {"mac", "name"}) -> {"ok": bool, "error": str | None}` — `name` stripped; `user_id = row.get("user_id") or row.get("_id")` from the snapshot (Task 16 adds offline rows); unknown MAC → `ValueError("device not found")`; calls the controller **without** holding `host.lock`; on success `snapshot.patch(mac, name=name)`; on failure `{"ok": False, "error": "UniFi did not confirm the rename (timeout or error). Try again."}`.
  - Row UI: ✎ swaps the name cell for an inline form; `hx-indicator` shows "saving…"; on `ok: false` the error text appears under the input and the input keeps its value (form not reset, panel not reloaded); on success the panel reloads.

- [ ] **Step 1: Tests** (Review Focus 4):

```python
def test_rename_puts_name_to_rest_user(monkeypatch): ...  # URL ends /rest/user/u1, json == {"name": "Kitchen"}, timeout == 30
def test_rename_non_200_is_false(monkeypatch): ...
def test_rename_updates_snapshot_on_success(tmp_path): ...
def test_rename_empty_clears_name(tmp_path): ...  # client.rename called with ("u1", "")
def test_rename_failure_returns_error_and_keeps_snapshot(tmp_path): ...
def test_rename_unknown_mac_is_400(client): ...
def test_hostile_name_rendered_escaped(client):
    ...  # snapshot name '<script>x</script>"é' -> HTML contains '&lt;script&gt;' and no raw '<script>x'
def test_rename_does_not_hold_lock(tmp_path): ...  # client.rename asserts host.lock.locked() is False
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat: rename devices in UniFi from the Clients tab`

---

## Phase 6: Blocked list from UniFi (spec §7)

### Task 14: Measure blocked-list endpoints (spike, no product code)

Run only when the controller is healthy (`stat/sta` answers in < 2s). Read-only, from the box so the key never leaves it: `ssh root@<box-ip> 'docker exec -i unifi_watchdog python -'`. One request per candidate, ≥ 10s apart, `timeout=60`, print only status, elapsed seconds, row count, and whether rows carry `blocked`, `_id`, `mac`, `name`.

- [ ] **Step 1:** Measure, in this order:
  1. `POST stat/alluser` `{"type": "blocked", "conn": "all"}`
  2. `GET rest/user?blocked=true`
  3. `GET /proxy/network/integration/v1/sites` → site id, then `GET …/sites/{id}/clients?limit=200` (does it include offline / blocked?)
- [ ] **Step 2:** Cross-check: the candidate's blocked MAC set must equal the controller's blocked set (compare with the daemon's own `state.json` blocked MACs; every daemon-blocked MAC must be present).
- [ ] **Step 3:** Pick the fastest correct candidate. If none qualifies, the fallback is full `GET rest/user` at most every 15 min. Write the result (endpoint, timing, fields) into spec §7 under a "Measured" line, and implement `UnifiClient.get_blocked_checked` in Task 16 against it.
- [ ] **Step 4: Commit** the spec update.

### Task 15: Block annotations, "released manually", engine decisions

**Files:**
- Modify: `app/state.py`, `app/state_migrate.py`, `app/engine.py`, `app/extensions/blocked/extension.py`, `app/extensions/iphone_guard/extension.py`, `app/extensions/rules/extension.py`
- Test: `tests/test_block_annotations.py`

**Interfaces:**
- Produces (`State`): `blocked: dict[str, dict]` = `{mac: {"since": datetime, "by": str, "released": bool}}`; `mark_blocked(mac, by: str, at: datetime | None = None)`, `mark_unblocked(mac)` (drops the annotation), `mark_released(mac)`, `clear_released(mac)` (drops the annotation), `is_blocked(mac) -> bool` (annotation present and not released), `is_released(mac) -> bool`, `annotation(mac) -> dict | None`. Saved as `"blocked": {mac: {"since": iso, "by": str, "released": bool}}`; migration converts the old `blocked` list + `blocked_at` to `by: "unknown"`, `released: False`.
- Engine: `block` stamps `by = a.ext`; skips a MAC that `is_blocked` **or** `is_released`. `unblock` acts only on annotated, non-released MACs (rules never release external blocks).
- Reconcile from the fresh snapshot (in `BlockedExtension.tick`): an annotated, non-released MAC that appears in `stat/sta` with `blocked` false and whose `since` is older than `2 × CHECK_INTERVAL` (grace for a block still propagating) → `state.mark_released(mac)` + log verb `released` with `ext="blocked"`.
- iPhone Guard skips released MACs. `BlockedExtension.handle("clear_released", {"mac"})` → `clear_released`.

- [ ] **Step 1: Tests**

```python
def test_manual_unblock_in_unifi_is_respected(tmp_path):
    ...  # guard blocks iPhone X (since = now-10min); snapshot shows X online, blocked False -> released; next tick: no block action for X
def test_recent_block_within_grace_not_released(tmp_path): ...  # since = now-30s -> not released
def test_rule_unblock_ignores_external_block(tmp_path): ...  # MAC not annotated -> curfew 'else: unblock' does nothing
def test_clear_released_lets_rule_block_again(tmp_path): ...
def test_migration_from_list_format(tmp_path): ...
def test_block_records_by_extension(tmp_path): ...  # annotation["by"] == "iphone-guard"
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5: Commit** — `feat: respect manual unblocks in UniFi; rules only release their own blocks`

### Task 16: Remote blocked cache, Blocked tab, "Show offline"

**Files:**
- Create: `app/core/remote_blocked.py`
- Modify: `app/unifi_client.py` (`get_blocked_checked`), `app/core/runner.py` (kick the cache), `app/extensions/blocked/{extension.py, templates/tab.html}`, `app/extensions/clients/{extension.py, templates/toolbar.html}`
- Test: `tests/test_remote_blocked.py`, `tests/test_blocked_tab.py`

**Interfaces:**
- Consumes: the endpoint chosen in Task 14.
- Produces:
  - `UnifiClient.get_blocked_checked() -> tuple[list[dict], bool]` (endpoint from Task 14, `timeout=60`; for the `rest/user` fallback, filter `blocked` true client-side).
  - `RemoteBlockedCache(fetch, min_interval: float = 900, clock=time.monotonic, wall=datetime.now)`: `.refresh_if_due() -> None` (no-op if fetched within `min_interval` or a refresh is in flight; runs the fetch on a daemon thread so the runner never waits); `.get() -> tuple[list[dict], datetime | None]` (rows, as-of). The first fetch happens on the first runner step, not in a burst at import.
  - Runner `step()` calls `remote_blocked.refresh_if_due()` when present.
  - Reconcile (extends Task 15): an annotated, non-released MAC missing from a successful remote fetch (and past grace) → released.
  - Blocked tab rows = remote rows joined with annotations: Name · MAC · Type (randomized / hardware) · Blocked by (`ext.name`, `Manual`, or `UniFi / external`) · Since · Expires; header shows "as of HH:MM"; a **Released manually** section lists released annotations with a **Clear** button (`clear_released`). Sorted per `UiState.view("blocked")`.
  - Clients `show_offline` toggle (hidden until the cache has data): appends remote rows not in the snapshot, dimmed, with "as of HH:MM"; rename / Unblock / Allow work on them (`user_id` from the remote row's `_id`). The toggle label matches what the endpoint returns ("Show blocked offline devices" if it returns only blocked).

- [ ] **Step 1: Tests**

```python
def test_cache_respects_min_interval(): ...  # fake clock: two calls within 900s -> one fetch
def test_cache_failure_keeps_previous_rows(): ...
def test_cache_refresh_does_not_block_caller(): ...  # fetch waits on an Event; refresh_if_due returns immediately
def test_blocked_tab_marks_external_blocks(client): ...  # remote row without annotation -> "UniFi / external", no expiry
def test_blocked_tab_shows_as_of_and_released_section(client): ...
def test_external_block_never_expires(tmp_path): ...
def test_show_offline_adds_dimmed_remote_rows(client): ...
def test_runner_never_calls_full_user_list_per_step(tmp_path): ...  # 10 steps within 900s -> get_blocked_checked called once
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5: Commit** — `feat: Blocked tab shows UniFi's blocked list with daemon annotations`

---

## Phase 7: Rules tab, pins, Activity (spec §8, §9)

### Task 17: Rules tab table + pins

**Files:**
- Modify: `app/extensions/rules/{extension.py, templates/tab.html}`, `app/web/templates/partials/tabbar.html`, `app/web/static/dashboard.js`
- Create: `app/extensions/rules/templates/detail.html`
- Test: `tests/test_rules_tab.py`

**Interfaces:**
- Consumes: table macros (Task 11), `UiState.view("rules")` and pins (Task 9).
- Produces: Rules tab table columns: **Name**, **Matches** (MAC values shown as device names from snapshot or `state.device_names`, else the MAC; other match keys as `key = value`), **Schedule** (`22:00–07:00` or `Always`), **Action** (`block` or `block / else unblock`), **On** (switch → `handle("toggle")`), **Last fired** (latest log entry with `ext == "rules"` and `rule == name`, excluding `connected`/`disconnected`; `Never`), **☆**. Group by `prefix` = text before the first `-`, `_` or space; a group forms with ≥ 2 rules, others in `Other`. Clicking a row expands `detail.html` (spec, log).
  - ☆ → `POST /ui/pins {"ref": "rules/<name>"}`. Tab bar renders each pin after the extension tabs as `<rule name> ★` loading `GET /x/rules/tab?rule=<name>` (detail only). A pin whose rule no longer exists or whose extension is disabled is skipped in the bar (kept in state).

- [ ] **Step 1: Tests** (Review Focus 5 for pins):

```python
def test_rules_table_sorted_and_grouped_by_prefix(client): ...  # kids-curfew, kids-weekend -> group "kids" (2); guest-night -> Other
def test_matches_shows_device_name_for_mac(client): ...
def test_last_fired_ignores_presence_entries(client): ...
def test_pin_adds_tab_and_unpin_removes(client): ...
def test_pin_to_deleted_rule_is_skipped(client): ...  # ui.pins has rules/ghost -> 200, no "ghost" tab
def test_pins_hidden_when_rules_extension_disabled(client): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat: Rules tab with sort, prefix groups and pinnable rules`

### Task 18: Activity tab

**Files:**
- Create: `app/web/templates/partials/activity.html`
- Modify: `app/web/routes_ext.py` or a new `app/web/routes_global.py` (`GET /partials/activity`)
- Test: `tests/test_activity.py`

**Interfaces:**
- Consumes: `verb_label` (Task 8), `UiState.view("activity")`.
- Produces: newest-first table of the last 200 log entries: Time · Event (`verb_label(verb, ext name)`) · Device (display name from snapshot / `device_names`, MAC underneath) · Details (`message`). Filters: extension select (all + `registry.all()` + Manual) and device text (matches MAC or name), saved to the view. Entries whose `ext` is unknown show the raw ext id.

- [ ] **Step 1: Tests** — `test_activity_uses_human_labels` ("Blocked by iPhone Guard"), `test_activity_filters_by_extension_and_device`, `test_activity_filter_persists`, `test_unknown_ext_does_not_crash`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat: merged Activity tab with filters`

### Task 20: Controller Health extension (spec §12) — run BEFORE Task 19

**Files:**
- Create: `app/extensions/controller_health/{__init__.py, extension.py, monitor.py, verdict.py, sparkline.py, templates/tab.html}`
- Modify: `app/extensions/base.py` (`on_step`), `app/core/runner.py` (call it), `app/core/snapshot.py` (record fetch duration), `app/unifi_client.py`, `app/web/labels.py`
- Test: `tests/test_ext_controller_health.py`, `tests/test_health_verdict.py`, `tests/test_sparkline.py`, `tests/test_unifi_client.py`, `tests/test_runner.py`

**Interfaces:**
- Consumes: `Extension`, `Field`, Host, Runner, `verb_label`, `Notifier.send`.
- Produces:
  - `Extension.on_step(host) -> None` default no-op; `Runner(..., on_step: Callable[[], None] | None = None)` calls it after every `snapshot.refresh()` (rules paused or not), exceptions printed and swallowed. `build_host` wires it to call `ext.on_step(host)` for each `registry.enabled()`.
  - `ClientSnapshot.status()` gains `duration_s: float | None` (last fetch, monotonic) and the snapshot keeps `timings() -> list[tuple[datetime, float, bool]]` (last 120 fetches).
  - `UnifiClient.get_devices_checked() -> (list, bool)` (`GET stat/device`, timeout 45) and `get_health_checked() -> (list, bool)` (`GET stat/health`, timeout 45).
  - `monitor.py`: `HealthMonitor(fetch_devices, fetch_health, clock=time.monotonic, wall=datetime.now, retain=288)`; `.poll_if_due(min_interval_s: float) -> None` (no-op if polled within interval or in flight; runs on a daemon thread); `.samples() -> list[dict]` with keys `at, cpu_pct, mem_pct, load1, load5, load15, uptime_s`; `.subsystems() -> list[dict]` (`subsystem, status`); `gateway(devices) -> dict | None` picks the entry whose `type` is in `("udm", "ugw", "uxg")`, else None. Field parsing: `system-stats.cpu`, `system-stats.mem` (strings → float), `sys_stats.loadavg_1/5/15` (strings → float), `uptime` (int); missing / unparsable → None, never raise.
  - `verdict.py`: `verdict(timings, latest_sample) -> tuple[str, str]` returns `(level, reason)` with level in `Unknown | Healthy | Strained | Unhealthy` per spec §12 thresholds (constants `LOAD_WARN=8`, `LOAD_CRIT=16`, `MEM_WARN=85`, `MEM_CRIT=95`, `LATENCY_WARN_S=5`); reason names the first rule that fired (e.g. `"memory 88% ≥ 85%"`).
  - `sparkline.py`: `sparkline(values: list[float | None], width=160, height=32) -> str` — SVG `<polyline>` points string scaled to min/max, Nones skipped, `""` for < 2 values.
  - `ControllerHealthExtension`: `id="controller-health"`, `name="Controller Health"`, `order=60`, settings `[Field("poll_minutes","number","Poll every (minutes)", default=5, min=2), Field("notify_on_unhealthy","bool","Notify when unhealthy", default=False)]`; `on_step` calls `monitor.poll_if_due(poll_minutes*60)` then recomputes the verdict and, on change, appends a log entry `{verb: "health_changed", ext: "controller-health", message: "<level>: <reason>"}` via `host.mutate`, and if `notify_on_unhealthy` sends one notify on entering and on leaving Unhealthy; `status_line` → the verdict level; tab context: verdict, reason, latest sample, last/p95 fetch time over the last hour, failure count in the last 10, subsystems, three sparklines.
  - `verb_label("health_changed", ...)` → `"Controller health changed"` (message carries the level).

- [ ] **Step 1: Tests**

```python
def test_gateway_picks_udm_and_parses_fields():
    devs = [{"type": "usw"}, {"type": "udm", "system-stats": {"cpu": "61.5", "mem": "88.1"},
            "sys_stats": {"loadavg_1": "27.19", "loadavg_5": "38.48", "loadavg_15": "34.62"}, "uptime": 235194}]
    s = parse_sample(gateway(devs))
    assert (s["cpu_pct"], s["mem_pct"], s["load1"], s["uptime_s"]) == (61.5, 88.1, 27.19, 235194)
def test_missing_or_bad_fields_are_none(): ...   # {"type": "udm", "system-stats": {"cpu": "n/a"}} -> cpu_pct None, no raise
def test_verdict_levels():
    ok = [(t, 0.4, True)] * 10
    assert verdict([], None)[0] == "Unknown"
    assert verdict(ok, {"load1": 2, "mem_pct": 40})[0] == "Healthy"
    assert verdict(ok, {"load1": 9, "mem_pct": 40}) == ("Strained", "load 9 ≥ 8")
    assert verdict(ok, {"load1": 2, "mem_pct": 96})[0] == "Unhealthy"
    assert verdict(ok[:7] + [(t, 10, False)] * 3, {"load1": 2, "mem_pct": 40})[0] == "Unhealthy"
def test_poll_respects_interval_and_single_flight(): ...  # fake clock; 2 calls within interval -> 1 fetch; blocked fetch -> second call returns at once
def test_history_capped_at_retain(): ...
def test_disabled_extension_never_polls(tmp_path): ...  # runner step with extension disabled -> get_devices_checked not called
def test_on_step_runs_while_rules_paused(): ...
def test_verdict_change_logged_once_and_notifies_when_enabled(tmp_path): ...
def test_tab_renders_without_data(client): ...  # Unknown chip, no crash, no sparkline
def test_tab_renders_cards_and_sparklines(client): ...
def test_sparkline_scales_and_skips_none(): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5: Commit** — `feat: Controller Health extension`

### Task 19: Docs and cleanup

**Files:**
- Modify: `README.md` (architecture → extensions, how to write an extension, UI state, new routes, `/api/*` kept), `.env.example` (`BLOCK_TTL_DAYS` is now only the default for the Blocked extension's setting), spec status → "implemented"
- Delete: any template / module left unused (`git grep` each before deleting)

- [ ] **Step 1:** `git grep -n "iphone_guard\|load_code_rules\|partials/rule/\|app.service"` → only migration code and README history remain.
- [ ] **Step 2:** `.venv/bin/pytest -q` → all PASS; `tests/test_file_sizes.py` PASS.
- [ ] **Step 3:** Live check happens only when the user asks to deploy (on-box image build, `deploy.sh`, rollback tag `unifi-watchdog:prev-*`). After deploy: open each tab, change sort/group, refresh the page and confirm the layout is kept; confirm the container log shows one `stat/sta` per interval regardless of open dashboards.
- [ ] **Step 4: Commit** — `docs: document the extension system`

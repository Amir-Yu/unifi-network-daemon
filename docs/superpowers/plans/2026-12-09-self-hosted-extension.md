# Self-Hosted Extension Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Commits:** the owner's rule is never to commit unless asked. Tasks therefore end with a green test run, not a commit step. Run tests with `.venv/bin/python -m pytest -q` from the repo root.

**Goal:** A non-core `self-hosted` extension that names the service behind each LAN IP by fingerprinting it, groups services by Docker host using the Clients group rules, and lets the owner label unknowns.

**Architecture:** Web Ports' shared `ServiceProber` keeps finding open ports. A new `Fingerprinter` (background pool, TTL cache, same pattern as the prober) fetches signals from each open port. A pure `identify()` function merges signals with a YAML signature table, the hostname and any owner label into one record. The extension renders from cache only.

**Tech Stack:** Python, FastAPI + Jinja + htmx (existing), `requests` (existing dependency) for fingerprint GETs, PyYAML (existing) for the table.

**Spec:** `docs/superpowers/specs/2026-12-09-self-hosted-extension-design.md`

## Global Constraints

- Extensions are packages under `app/extensions/<id>/` with `make(deps) -> Extension`; this one is `id = "self-hosted"`, `name = "Self-Hosted"`, not core, `order = 60`.
- Rendering reads only cached data; all network work runs in a background pool (never in a request or in `annotate`).
- Source files <= 300 lines (`tests/test_file_sizes.py`), applies to `.py` and `.html`.
- Fingerprint requests: read-only GET, timeout 2 s, body capped at 64 KB, no credentials sent, `verify=False` for the probe only, never follow redirects off the same host.
- Fingerprint TTL setting `fingerprint_ttl_minutes`: number, default 60, min 5.
- Confidence levels exactly: `certain`, `likely`, `guess`.
- Labels keyed by lowercase MAC, falling back to IP; stored in extension state, not as a settings Field.
- Override file `data/signatures.yml` merges over the built-in `app/extensions/self_hosted/signatures.yml` by `name`; a bad entry is skipped and logged, a bad file is ignored with one logged error.
- Tests never touch the network (`tests/conftest.py` guard); use fakes.
- Hostile text (page titles, hostnames) is always autoescaped by Jinja; never use `|safe`.

## Review Focus

- A page title or hostname containing `<script>`: rendered escaped (Task 5).
- A fingerprint target that hangs or returns a huge body: bounded by timeout and 64 KB cap, never blocks a render (Task 3).
- A signature entry with a missing/odd field type in the owner's override: skipped, others still load (Task 1).
- Two signals that disagree (title says Grafana, endpoint says Portainer): stronger wins, conflict noted (Task 2).
- A client with no IP, no MAC, or an offline device: no probe, no crash, row simply has no service (Task 4).

---

## File Structure

- Create `app/extensions/self_hosted/__init__.py`: `make(deps)`.
- Create `app/extensions/self_hosted/signatures.yml`: built-in table (~40 apps).
- Create `app/extensions/self_hosted/signatures.py`: load/merge/validate the table, derive ports.
- Create `app/extensions/self_hosted/identify.py`: pure signal matching and confidence.
- Create `app/extensions/self_hosted/fingerprint.py`: background `Fingerprinter` (fetch signals, cache).
- Create `app/extensions/self_hosted/extension.py`: the extension (columns, tab, label command).
- Create `app/extensions/self_hosted/templates/{tab.html,col_service.html,col_host.html}`, `static/ext.css`.
- Modify `app/service_probe.py`: accept an `extended_ports` list; remove hard-coded `EXTENDED_PORTS`.
- Modify `app/main.py`: load the table, build prober + fingerprinter, pass in `deps`.
- Modify `README.md`: document the extension and `data/signatures.yml`.
- Tests: `tests/test_self_hosted_signatures.py`, `_identify.py`, `_fingerprint.py`, `_ext.py`.

---

### Task 1: Signature table and loader

**Files:**
- Create: `app/extensions/self_hosted/signatures.yml`, `app/extensions/self_hosted/signatures.py`, `app/extensions/self_hosted/__init__.py` (empty for now)
- Test: `tests/test_self_hosted_signatures.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Signature: name: str; ports: tuple[tuple[int, str], ...] = (); endpoint: dict | None = None; title: str | None = None; favicon: str | None = None; cert: str | None = None; hostname: str | None = None` (`endpoint` = `{"path": str, "contains": str}`; `title`/`cert`/`hostname` are case-insensitive regex strings).
  - `load_signatures(builtin: Path, override: Path | None = None, log=logging.getLogger(__name__)) -> list[Signature]`
  - `extended_ports(sigs: list[Signature]) -> list[tuple[int, str]]`: unique `(port, scheme)` over all entries, sorted by port.

- [ ] **Step 1: Write failing tests**
  - `test_builtin_table_loads`: loading the shipped file yields >= 30 signatures, unique names, and includes `Jellyfin` with a port `(8096, "http")`.
  - `test_override_replaces_same_name_and_adds_new`: tmp override with `Jellyfin` (different `ports`) and a new `MyApp`; result has the override's Jellyfin and `MyApp`, other built-ins intact.
  - `test_bad_entry_skipped_with_log`: override entry where `ports` is a string and another where `name` is missing; both skipped, a log record mentions the entry position, valid entries still load (use `caplog`).
  - `test_bad_override_file_ignored`: override containing `: : :`; built-ins returned, one error logged.
  - `test_missing_override_is_fine`: `override=None` and a nonexistent path both return built-ins.
  - `test_extended_ports_are_unique_and_sorted`.
  - `test_invalid_regex_entry_skipped`: `title: "("` is skipped.

- [ ] **Step 2: Run to verify failure** — `.venv/bin/python -m pytest tests/test_self_hosted_signatures.py -q` → FAIL (import error).
- [ ] **Step 3: Implement `signatures.py`** per the interfaces above. Validate each entry: `name` non-empty str; `ports` list of `[port:int, scheme:"http"|"https"]`; regex fields must compile; unknown keys ignored.
- [ ] **Step 4: Write `signatures.yml`** with ~40 apps (list in the spec), each with a comment saying what it is. Give only `ports`, `title`, `hostname` and, where known with certainty, `endpoint` (Jellyfin `/System/Info/Public` contains `"ProductName"`; Plex `/identity` contains `MediaContainer`; Portainer `/api/system/status` contains `"Version"`; Home Assistant `/api/` contains `"API running"`). **Do not invent `favicon` hashes**: leave the field out until verified against a real instance on the owner's LAN.
- [ ] **Step 5: Run tests** — expect PASS, then full suite green.

### Task 2: Pure identification (`identify`)

**Files:**
- Create: `app/extensions/self_hosted/identify.py`
- Test: `tests/test_self_hosted_identify.py`

**Interfaces:**
- Consumes: `Signature` from Task 1.
- Produces:
  - `@dataclass(frozen=True) class Signals: port: int; scheme: str; title: str = ""; server: str = ""; favicon: str = ""; cert: str = ""; endpoint_hits: tuple[str, ...] = ()` (`endpoint_hits` = names of signatures whose endpoint check passed; `version: str = ""` also present).
  - `@dataclass(frozen=True) class Service: name: str; confidence: str; why: str; port: int; scheme: str; url: str; version: str = ""; label: str | None = None; conflict: str | None = None; raw_title: str = ""`
  - `identify(ip: str, signals: Signals, sigs: list[Signature], hostname: str = "", label: str | None = None) -> Service`

- [ ] **Step 1: Write failing tests**
  - label wins: `label="Kitchen NAS"` → `name == "Kitchen NAS"`, `confidence == "certain"`, `why == "set by you"`.
  - endpoint hit alone → `certain`, `why` mentions the endpoint, version carried through.
  - title match alone → `likely`; two agreeing signals raise one level, capped at `certain`: title (likely) + hostname match → `certain`.
  - hostname alone → `guess`; default port alone → `guess`.
  - conflict: endpoint says Portainer, title says Grafana → `name == "Portainer"`, `conflict` mentions Grafana.
  - no match → `name == "n/a"`, `confidence == "guess"`, `raw_title` kept.
  - url built as `scheme://ip` (port omitted when 80/443) else `scheme://ip:port`.
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement.** Score each signature by its matching signals using the spec's table (endpoint=certain, favicon/title/server/cert=likely, hostname=likely if another signal agrees else guess, port=guess); pick the highest-ranked signature; each extra agreeing signal raises one level up to `certain`; any different signature with a signal becomes `conflict`.
- [ ] **Step 4: Run tests** — PASS.

### Task 3: Background fingerprinter

**Files:**
- Create: `app/extensions/self_hosted/fingerprint.py`
- Test: `tests/test_self_hosted_fingerprint.py`

**Interfaces:**
- Consumes: `Signature`, `Signals`.
- Produces: `class Fingerprinter: __init__(self, sigs, ttl=3600, timeout=2.0, fetch=None, executor=None, clock=None)`; `lookup(self, ip: str, port: int, scheme: str) -> Signals | None` (cached; schedules a background probe when missing or stale, returns last known or `None`); `set_signatures(self, sigs)`; `set_ttl(self, seconds)`.
- `fetch(url: str, timeout: float) -> tuple[int, dict, bytes]` is the injectable HTTP layer (status, headers, body capped at 64 KB); the default uses `requests.get(..., verify=False, allow_redirects=False, stream=True)` and reads at most 64 KB.

- [ ] **Step 1: Write failing tests** with a fake `fetch` and an inline executor:
  - `test_lookup_returns_none_then_signals_after_probe` (probe runs through the executor).
  - `test_title_and_server_extracted` from an HTML body and `Server` header; title is truncated to 200 chars.
  - `test_endpoint_probe_hits`: fake returns JSON containing the signature's `contains` for its path → `endpoint_hits == ("Jellyfin",)`; a 404 or non-matching body → no hit.
  - `test_body_cap`: fetch layer given a 10 MB body is only asked to return 64 KB (assert the default fetch's read limit via a unit test of the cap helper).
  - `test_failure_is_cached_as_empty_signals_and_retried_after_ttl`: fetch raises → `Signals(port, scheme)` with no data; second lookup within TTL does not re-fetch; after clock advance it does.
  - `test_never_probes_inline`: with an executor that queues, `lookup` returns without calling `fetch`.
  - `test_timeout_error_does_not_raise`.
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement.** Pool of 4 workers (builder's call), cache keyed `(ip, port)`, pending set to avoid duplicate probes, lock like `ServiceProber`. Per probe: GET `/` (title via regex on the first 64 KB, plus the `Server` header); GET each signature endpoint, only for signatures whose `ports` include this port or that declare no ports; fetch the favicon only if any signature has a `favicon` hash (hash = first 16 hex chars of `sha256(body)`, documented in the `signatures.yml` header). TLS-certificate signal: only if the `cryptography` package is importable (read the peer cert with `ssl.get_server_certificate`, match subject/SAN); otherwise skip it and log once. The spec allows dropping this signal.
- [ ] **Step 4: Run tests** — PASS.

### Task 4: The extension (context, columns, labels)

**Files:**
- Create: `app/extensions/self_hosted/extension.py`; fill `__init__.py` with `make(deps)` returning `SelfHostedExtension(deps.get("prober"), deps.get("fingerprinter"), deps.get("signatures", []))`
- Test: `tests/test_self_hosted_ext.py` (use `tests/web_host.build_host`)

**Interfaces:**
- Consumes: `ServiceProber.lookup(ip, extended=True) -> list[{"port","scheme","url"}]`, `Fingerprinter.lookup`, `identify`, `match_group(client, rules) -> str | None` from `app/extensions/clients/groups.py`, `UiState(host.state).group_rules()`.
- Produces: `SelfHostedExtension` with `id="self-hosted"`, `order=60`, `settings=[Field("fingerprint_ttl_minutes","number","Fingerprint cache (minutes)",default=60,min=5)]`, `tab_template="self-hosted/tab.html"`; methods:
  - `services(host, client) -> list[Service]` (empty when the client has no IP, the prober is `None`, or Web Ports is disabled; never raises).
  - `annotate(host, client) -> {"service": Service | None, "host_group": str}` (best service = highest confidence; `host_group` from `match_group` else `"Ungrouped"`).
  - `client_columns(host) -> [Column("service","Service","self-hosted/col_service.html"), Column("host","Host","self-hosted/col_host.html")]`.
  - `handle(host, "label", payload)` with `{"mac"|"ip", "label"}`: strips, caps at 64 chars, empty clears; stores `labels` dict under `host.state.set_ext_setting(self.id, "labels", ...)` inside `host.mutate`; raises `ValueError` if neither mac nor ip.
  - `tab_context(host, args)` → `{"groups": [{"name", "rows": [...]}], "web_ports_on": bool, "unknown": int}`; rows sorted unknown-first inside a group; groups ordered with `Ungrouped` last.
  - `status_line(host)` → `"N services identified"`.

- [ ] **Step 1: Write failing tests** with a fake prober and fingerprinter:
  - `test_services_empty_without_ip_or_prober_or_web_ports`.
  - `test_annotate_names_service_and_host_group` using a group rule with prefix `docker-`.
  - `test_label_command_saves_and_clears_and_wins`: label set → next `services()` shows `label`; empty label clears; MAC key lower-cased; IP fallback; neither → `ValueError`.
  - `test_label_survives_ip_change` (keyed by MAC).
  - `test_tab_groups_unknown_first_and_ungrouped_last`.
  - `test_columns_contributed_to_clients`: `ClientsExtension.available_columns` includes `service` and `host` only when enabled.
  - `test_offline_client_without_ip_does_not_crash`.
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement** as specified. TTL setting is applied to the fingerprinter in `on_step(host)` (cheap, idempotent): `fingerprinter.set_ttl(minutes*60)`.
- [ ] **Step 4: Run tests** — PASS.

### Task 5: Templates and styling

**Files:**
- Create: `app/extensions/self_hosted/templates/tab.html`, `col_service.html`, `col_host.html`, `static/ext.css`
- Test: add to `tests/test_self_hosted_ext.py`

**Interfaces:**
- Consumes: Task 4 contexts; `render_fields` macro (`macros/fields.html`); chip style `.chip` (`controls.css`).

- [ ] **Step 1: Write failing tests** (render via the web client like `tests/test_clients_tab.py`):
  - the tab shows service name, a text confidence chip (`certain`/`likely`/`guess`), the why text, and the IP linked to the service URL.
  - `test_hostile_title_is_escaped`: a service with `raw_title="<script>alert(1)</script>"` renders `&lt;script&gt;` and no raw `<script>`.
  - `test_label_form_posts_to_label_command`: each row has a form `hx-post="/x/self-hosted/cmd/label"` with hidden `mac`/`ip` and a text input `label` (maxlength 64).
  - `test_empty_state_when_web_ports_off`: message says Self-Hosted needs Web Ports.
  - Clients tab shows the Service column cell with the name when known, empty otherwise.
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement** the templates following `web_ports/templates/tab.html` and `iphone_guard/templates/tab.html`: settings section via `render_fields`, then a table per host group with a `group-head`-style heading and a count; label form inline in the last column with a Save button aligned per the existing `form.field`/button rules; keep each file well under 300 lines.
- [ ] **Step 4: Run tests** — PASS, then full suite.

### Task 6: One port list (prober + main wiring)

**Files:**
- Modify: `app/service_probe.py` (remove `EXTENDED_PORTS`; `ServiceProber.__init__(..., extended_ports=None)` uses `extended_ports` when given, else `DEFAULT_PORTS`)
- Modify: `app/main.py` (around the `deps` dict)
- Test: `tests/test_service_probe.py`, `tests/test_build_host.py`

**Interfaces:**
- Consumes: `load_signatures`, `extended_ports` from Task 1; `Fingerprinter` from Task 3.
- Produces: `deps["prober"]` built as `ServiceProber(extended_ports=DEFAULT_PORTS + table ports, deduplicated)`, `deps["fingerprinter"]`, `deps["signatures"]`.

- [ ] **Step 1: Write failing tests:** `test_extended_ports_come_from_the_given_list` (extended scan finds a port only present in `extended_ports`); `test_without_extended_ports_extended_equals_basic`; `test_build_host_wires_fingerprinter_and_signatures` (deps contain the three keys; table path override honours `SIGNATURES_PATH` env, default `data/signatures.yml`... **default is next to `STATE_PATH`'s directory**, the builder resolves it the same way `STATE_PATH` is resolved).
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement.** Keep the existing `lookup(ip, extended=False)` behaviour and cache keying. Update the existing tests that referenced `EXTENDED_PORTS` (`grep -rn EXTENDED_PORTS tests app`).
- [ ] **Step 4: Run full suite** — green.

### Task 7: Docs and live smoke check

**Files:**
- Modify: `README.md` (new "Self-Hosted" section: what it does, confidence levels, `data/signatures.yml` format with one example entry and the merge-by-name rule, "needs Web Ports")

- [ ] **Step 1: Write the README section.**
- [ ] **Step 2: Local smoke:** start the app locally the way `README.md` describes (dry run), open the dashboard, turn on Web Ports and Self-Hosted, confirm the tab appears, a service gets named on a known LAN host, and a label sticks after reload. Report what was observed; do not claim visual correctness without having looked.
- [ ] **Step 3: Full test run** — `.venv/bin/python -m pytest -q` green.

---

## Self-review notes

- Spec coverage: pipeline (T3, T4), signals and confidence (T2), YAML table + override + one port list (T1, T6), grouping (T4), labels (T4), UI/columns (T4, T5), settings TTL (T4), failure behaviour and caps (T3), testing (all), docs (T7).
- Known deviation: the TLS-certificate signal is conditional on `cryptography` being installed, otherwise skipped. The spec lists it as droppable.
- Favicon hashes ship empty: they must come from real instances, so the signal exists in code but is inert until the owner adds entries.

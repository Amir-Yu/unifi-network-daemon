# UniFi Rule Engine Daemon

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/R5W72C4HNU)

If this project keeps your network a little calmer, you can [buy me a coffee on Ko-fi](https://ko-fi.com/R5W72C4HNU). Thank you! ☕

A headless daemon + web dashboard that enforces declarative network rules on a
UniFi controller. A background runner polls the UniFi Network API for connected
clients, each enabled **extension** evaluates them on every tick, and the engine
issues block / unblock / kick commands. A FastAPI dashboard (HTMX) shows live
clients, blocked devices, rules, controller health and an activity log, and
lets you run manual actions.

Primary use case: a network-level guard that blocks unknown iPhones unless they
are on an allow-list, plus time-windowed rules (e.g. kids' curfew).

---

## Screenshots

All screenshots use made-up devices (see [Try it without a controller](#try-it-without-a-controller)).

**Clients**: every device with its name, IP, MAC, web services, network and traffic.

![Clients tab](docs/screenshots/clients.png)

**Blocked**: what UniFi has blocked, with one-click unblock and automatic expiry of randomized-MAC blocks.

![Blocked tab](docs/screenshots/blocked.png)

**Self-Hosted**: names the service behind each LAN IP by fingerprinting it.

![Self-Hosted tab](docs/screenshots/self-hosted.png)

**Controller Health**: whether the UniFi controller is coping, with trends.

![Controller Health tab](docs/screenshots/controller-health.png)

---

## Architecture

```
UniFi Controller ◀──▶ UnifiClient
                        │  stat/sta (runner only)       stat/alluser (blocked cache)
                        ▼
   Runner ──▶ ClientSnapshot ──▶ web layer (reads only)
     │            ▲
     │            └── RemoteBlockedCache (UniFi's own blocked list)
     ├──▶ Engine ──▶ enabled extensions' tick() ──▶ actions ──▶ UnifiClient
     └──▶ each extension's on_step(host)
   State (state.json) · UiState (view state inside State.ui) · Host (shared handle)
```

- **`UnifiClient`** (`app/unifi_client.py`) — thin REST wrapper (`X-API-KEY`
  auth, TLS verification off for self-signed controller certs). Reads
  `stat/sta`; writes `block-sta` / `unblock-sta` / `kick-sta` / `forget-sta`
  and renames.
- **Runner** (`app/core/runner.py`) — the only loop, and the only reader of
  `stat/sta`. Each cycle refreshes the snapshot, kicks the remote blocked
  cache, calls every enabled extension's `on_step`, and, while rules are
  active, hands the rows to the Engine. Engine Stop/Start pause the rules, not
  the fetch.
- **`ClientSnapshot`** (`app/core/snapshot.py`) — in-memory copy of the client
  list with its age, fetch timings and failure back-off. The web layer reads
  it and never calls the controller for reads, so any number of open
  dashboards cost one `stat/sta` per interval.
- **Remote blocked cache** (`app/core/remote_blocked.py`) — UniFi's own blocked
  list (`POST stat/alluser {"type":"blocked","conn":"all"}`), because blocked
  devices are usually offline and absent from `stat/sta`. Fetched on a
  background thread, single-flight, at most every 2 minutes and right after a
  manual block/unblock; a failed fetch keeps the last good list.
- **`Engine`** (`app/engine.py`) — runs each enabled extension's `tick`,
  applies the returned actions, honors `DRY_RUN`, and records who blocked what
  (block annotations: an extension id, `manual`, or `unknown` for blocks that
  predate the upgrade).
- **`State`** (`app/state.py`, `app/state_migrate.py`) — JSON-persisted
  (`state.json`): blocked MACs and their annotations, per-extension enabled
  flags and settings, presence, device names, the action log, and the UI view
  state. Older files are migrated on load.
- **`UiState`** (`app/core/ui_state.py`) — sort, grouping, filter, collapsed
  groups, active tab and pins, stored server-side in `State.ui` so every
  browser sees the same layout and a panel refresh never resets it. Stored
  values are validated on read.
- **`Host`** (`app/core/host.py`) — the handle shared by the web layer, runner
  and extensions: `client`, `state`, `snapshot`, `lock`, `registry`, `runner`,
  `engine`, `remote_blocked`, `dry_run`, `save()`.
- **Registry** (`app/extensions/registry.py`) — discovers extensions: every
  subpackage of `app/extensions/` (not starting with `_`) exposes
  `make(deps)` returning an `Extension`. `deps` is built in `app/main.py`
  (`rules_path`, `client`, `prober`, `block_ttl_days`, `notifier`). Core
  extensions are always on; the others have a switch (`PUT /ext/{id}/enabled`).
- **Web** — FastAPI + HTMX, HTTP Basic Auth. The tab bar comes from the
  registry (one tab per enabled extension that has one), then **Activity**
  (merged log with filters) and **Settings**. Routes are generic
  (`/x/{ext}/...`), so adding an extension adds no route code.

### Extensions

| Id | Name | Core | What it does |
|----|------|:----:|--------------|
| `clients` | Clients | yes | Sortable, groupable client table; columns, badges and row actions come from the other extensions. Rename, kick, block. |
| `blocked` | Blocked | yes | Blocked devices with who blocked them, a TTL for randomized MACs (`ttl_days`, default from `BLOCK_TTL_DAYS`), manual release. |
| `rules` | Rules | no | Runs the YAML rules in `rules.yml`; sort, prefix groups, pinnable rules. |
| `iphone-guard` | iPhone Guard | no | Blocks iPhones not on its allowed list. |
| `web-ports` | Web Ports | no | Probes LAN devices for web UIs and links them from Clients. Optional extended scan (~60 more ports) for self-hosted apps. |
| `self-hosted` | Self-Hosted | no | Names the service behind each LAN IP (Jellyfin, Grafana…) by fingerprinting it; groups by host via the Clients group rules; lets you label unknowns. Needs Web Ports. |
| `controller-health` | Controller Health | no | Polls `stat/device` and `stat/health` (every 5 min, minimum 2); verdict, sparklines, optional notification. History is in memory only. |
| `uptime-kuma` | Uptime Kuma | no | Polls your Kuma instance's Prometheus `/metrics` in the background (default every 60 s, minimum 15); shows every monitor, down first. Needs `UPTIME_KUMA_URL` and `UPTIME_KUMA_API_KEY` in `.env`; read-only. |

### The Extension contract

`app/extensions/base.py`. Declare only what you use; every member except
identity defaults to contributing nothing.

| Member | Purpose |
|--------|---------|
| `id`, `name`, `description` | Identity. `id` is kebab-case, `name` Title Case. |
| `core` | `True` = always on, no switch. |
| `order` | Tab and column ordering (lower first). |
| `settings: list[Field]` | Typed settings (`mac_list`, `number`, `text`, `bool`; `default`, `min`). Stored in `state.json` under `extensions.<id>`, edited via `PUT /x/{ext}/settings`; read with `self.setting(state, key)`. |
| `tab_template`, `tab_context(host, args)` | The extension's tab (Jinja template, plus its context). |
| `client_columns(host)` | `Column`s added to the Clients table. |
| `row_actions(host, client)` | `RowAction(label, command, confirm)` buttons on a Clients row; run through `handle`. |
| `badges(host, client)` | Short labels on a Clients row. |
| `annotate(host, client)` | Extra fields merged into the row for the extension's own column templates. |
| `tick(clients, ctx)` | Engine step: return `Action`s. |
| `watches(ctx)` | MACs whose presence is tracked for this extension. |
| `on_step(host)` | Runner hook after each snapshot refresh (rules paused or not). Must not block: start slow work in a thread. |
| `handle(host, command, payload)` | Commands from `POST /x/{ext}/cmd/{command}`; raise `UnknownCommand` for unknown ones. |
| `pin_label(host, key)` | Tab-bar label for the pin `<id>/<key>`. |
| `status_line(host)` | One-line summary for the Settings tab. |

### How to write an extension

1. Create `app/extensions/my_ext/` (snake_case module, kebab-case id).
2. `__init__.py` exports `make(deps)`; `extension.py` holds the class. The
   registry maps the template prefix `<id>/` to the extension's own
   `templates/` folder, so `tab_template = "my-ext/tab.html"` is the file
   `app/extensions/my_ext/templates/tab.html` (no id subfolder); an
   optional `static/ext.css` is served at `/static/x/<id>/ext.css`.
3. The registry picks it up at startup; there is no other registration.

```python
# app/extensions/my_ext/extension.py
from app.extensions.base import Extension, Field
from app.rules import Action

class MyExtension(Extension):
    id = "my-ext"
    name = "My Ext"
    description = "Kicks anything named 'guest'"
    order = 70
    settings = [Field("word", "text", "Name contains", default="guest")]
    tab_template = "my-ext/tab.html"

    def tick(self, clients, ctx):
        word = self.setting(ctx.state, "word")
        return [Action("kick", (c.get("mac") or "").lower())
                for c in clients if word and word in (c.get("name") or "")]

    def tab_context(self, host, args):
        return {"word": self.setting(host.state, "word")}

    def status_line(self, host):
        return f"watching for {self.setting(host.state, 'word')!r}"

# app/extensions/my_ext/templates/tab.html
<div class="ext-tab" id="ext-my-ext"><p>Kicking names containing {{ word }}.</p></div>

# app/extensions/my_ext/__init__.py
from app.extensions.my_ext.extension import MyExtension

def make(deps):
    return MyExtension()
```

### Widget components

"Widgets" are the pieces an extension can plug into the dashboard. Each is
one member from the contract above; an extension can use any mix of them,
and the host renders them with no route or layout code on your side.

#### Tab

A full page in the tab bar (`tab_template` + `tab_context`). Jinja
template, with the context you return. Example: Controller Health's
verdict, metrics and sparklines.

```python
tab_template = "my-ext/tab.html"
def tab_context(self, host, args): return {"rows": ...}
```

- **Pros:** Full freedom: any Jinja/HTML layout, tables, charts, forms.
- **Cons:** Heaviest option: you own the template, the 300-line limit applies, and it only shows when the user opens the tab.

#### Pinned tab

A tab-bar shortcut to one item inside a tab, addressed as `<id>/<key>`
(`pin_label`). The label is what appears in the bar; return `None` to
skip. Example: pinning a single rule from Rules.

- **Pros:** Quick one-click access to a single item; no new template needed.
- **Cons:** Needs a tab that understands the key; label only, nothing else is shown.

#### Clients column

An extra cell on every Clients row (`client_columns` returning
`Column(key, label, template, sort_key)`). The template is rendered with
`c` (the row) and `host`; `sort_key` makes the header sortable. Pair it
with `annotate` to feed the template data computed by your extension.
Example: Web Ports' "Web" column.

- **Pros:** Data sits next to each device; sortable; reuses the Clients table.
- **Cons:** Adds width to a table that is already crowded; rendered per row, so keep templates cheap (no controller calls).

#### Row action

A button on a Clients row (`row_actions` returning
`RowAction(label, command, confirm)`). Clicking it posts to
`/x/{ext}/cmd/{command}`, which lands in your `handle`. Set `confirm` to
ask first. Example: Blocked's release, Clients' rename/kick/block.

- **Pros:** One click from the device; `confirm` guards destructive ones.
- **Cons:** Fixed button label, no custom input form; every action needs a `handle` command.

#### Badge

A short chip next to a client (`badges` returning strings). Use it for
state, not actions. Example: iPhone Guard's status chips.

- **Pros:** Zero template work, just return strings.
- **Cons:** Plain text chips only: no links, colors or sorting; cannot be clicked.

#### Settings field

A typed control on the Settings tab, declared as
`Field(key, type, label, help, default, min)`:

| `type` | Control | Stored as |
|--------|---------|-----------|
| `text` | text input | string |
| `number` | number input (`min` enforced) | int or float |
| `bool` | toggle | boolean |
| `choice` | dropdown (`choices=((value, label), ...)`) | one of the values |
| `mac_list` | list of MACs, comma or whitespace separated | lowercase MAC list |

Values are validated server-side (`Field.coerce`), saved in `state.json`
under `extensions.<id>`, and read with `self.setting(state, key)`.

- **Pros:** Validation, storage and UI come free; no template needed.
- **Cons:** Only the five field types; no grouping, conditional fields or custom layout.

#### Status line

One line of live text in the extension's Settings row (`status_line`),
e.g. "watching 3 devices".

- **Pros:** Cheap, always-visible health hint.
- **Cons:** One short line of text; not a place for detail or history.

#### Command endpoint

Not visible by itself, but behind every action and button: `handle(host,
command, payload)` answers `POST /x/{ext}/cmd/{command}`. Raise
`UnknownCommand` for anything you do not handle.

- **Pros:** One generic route serves every extension; no route code.
- **Cons:** JSON in, JSON out only; you validate `payload` yourself.

Non-widget hooks (`tick`, `watches`, `on_step`) run in the engine and
render nothing. Per-extension CSS goes in `static/ext.css`.

### External widgets

An external widget shows something that lives outside this daemon (another
service, a metrics endpoint, a notification channel). The dashboard's
Content-Security-Policy is `default-src 'self'` (`app/web/security.py`) and
the browser never talks to anything but this server, so **every external
widget is fetched server-side by an extension and rendered from the cached
result**. The page never loads third-party JS, CSS, images or iframes.

| Type | How it gets in | In this repo | Fits (not built) |
|------|----------------|--------------|------------------|
| Polled metrics endpoint | Background poll of a Prometheus `/metrics` page | `uptime-kuma` | Pi-hole, Grafana Agent, node_exporter |
| Polled JSON API | Background poll of a REST API | `controller-health` (UniFi `stat/health`) | Home Assistant, Proxmox, Portainer |
| LAN service probe | Probe the clients' IPs and ports, fingerprint the answer | `web-ports`, `self-hosted` | Any web UI on your LAN |
| Link-out | A link to the service's own UI from a Clients row | `web-ports` (Web column) | Any service with a UI |
| Outbound notification | Push a message from a hook | `controller-health` via the engine's `Notifier` | Any chat or push channel |
| Embedded iframe or script | The browser loads it directly | none, blocked by the CSP | Grafana panels, status pages |

#### Polled metrics endpoint

Pattern (see `app/extensions/uptime_kuma/`): `on_step` calls a monitor's
`poll_if_due(interval)`; the monitor runs one fetch at a time on a daemon
thread; the tab reads the last result via `snapshot()` and never calls the
service. Config comes from env vars (`UPTIME_KUMA_URL`,
`UPTIME_KUMA_API_KEY`, `UPTIME_KUMA_VERIFY_TLS`); without them the tab shows
"Not configured". The poll interval is a `number` setting with a minimum.

- **Pros:** the tab is instant and cannot hang on a slow service; one
  failed poll keeps showing the last good data; read-only, so low risk.
- **Cons:** data is as old as the interval; you write a parser per format
  (`metrics.py`); the API key sits in `.env`.

#### Polled JSON API

Same pattern and same files layout; only the fetch and parse differ.
`controller-health` is the reference, with history kept in memory.

- **Pros:** structured data, no text parsing; easy to chart with the
  verdict, metric grid and sparkline templates.
- **Cons:** each API has its own auth and pagination; history is lost on
  restart unless you persist it; mind the controller-side limits when the
  API is the UniFi controller itself.

#### LAN service probe

`web-ports` finds web UIs by connecting to ports; `self-hosted` names the
service from its response using `signatures.yml`. No credentials needed.

- **Pros:** zero config, finds things you forgot you ran; add a service by
  adding a signature.
- **Cons:** guesses can be wrong (shown as a `guess` chip); scanning more
  ports is slower and noisier; says nothing about the service's health.

#### Link-out

The cheapest widget: the Clients row links to the service's own page.

- **Pros:** nothing to poll, parse or secure; always current.
- **Cons:** you leave the dashboard; no status shown.

#### Outbound notification

Controller Health notifies when the verdict turns Unhealthy
(`notify_on_unhealthy`). Any extension can return a `notify` action from
`tick`, or call the notifier from a hook.

- **Pros:** you hear about problems without watching the dashboard.
- **Cons:** needs the notifier configured; a flapping source means noise
  unless you notify only on state changes, as Controller Health does.

#### Embedded iframe or script (not supported today)

Grafana panels, hosted status pages and vendor JS widgets load straight in
the browser, which the CSP forbids (`default-src 'self'`, `connect-src
'self'`, `img-src 'self' data:`). Allowing one means adding that single
origin to `frame-src` (or the relevant directive) in `security.py`, and the
widget must permit being framed.

- **Pros:** the richest display with no code on our side.
- **Cons:** weakens the CSP for everyone; the service must be reachable
  from the viewer's browser, not just the daemon; its own login, mixed
  content over plain HTTP, and no tests or caching here. Prefer polling the
  data and drawing it with the built-in widgets.

#### Adding one

1. Copy `app/extensions/uptime_kuma/` (monitor, fetch, extension, template).
2. Read config in `make(deps)` from `deps["env"]`; return an unconfigured
   extension instead of failing when it is missing.
3. Add the env vars to `.env.example` and a row to the Extensions table.

Rules of the road: no controller reads from the web layer (use `host.snapshot`
and `host.remote_blocked`); MACs are lowercase everywhere; every
`app/**/*.py` and `app/**/*.html` stays within 300 lines
(`tests/test_file_sizes.py`).

---

## Try it without a controller

`scripts/demo.py` runs the real dashboard on invented devices. Nothing is sent to a
controller or scanned on your network.

```bash
pip install -r requirements.txt
python scripts/demo.py          # http://127.0.0.1:8000, any username, password: demo-password-123
```

---

## Quick start (Docker)

```bash
cp .env.example .env       # then edit .env with real values
docker compose up -d --build
```

Dashboard: <http://localhost:8000> (auth: any username, password = `UI_PASSWORD`).

Logs / status:

```bash
docker compose logs -f
docker compose ps
```

> Start with `DRY_RUN=true` (default). Rules are evaluated and logged but **no
> block/unblock/kick is actually sent**. Flip to `false` only once behavior
> looks right.

## Quick start (local, no Docker)

```bash
pip install -r requirements.txt
export $(grep -v '^#' .env | xargs)      # or set vars manually
uvicorn app.web.app:app --host 0.0.0.0 --port 8000
```

Headless daemon only (no web UI):

```bash
python -m app.main
```

---

## Environment variables

Set in `.env` (Docker reads it automatically; locally export them). See
`.env.example` for a template.

| Variable          | Required | Default                     | Description |
|-------------------|:--------:|-----------------------------|-------------|
| `UNIFI_URL`       | yes      | `https://192.168.1.1:443`   | Base URL of the UniFi controller / gateway. Include scheme and port. |
| `UNIFI_TOKEN`     | **yes**  | —                           | UniFi API key, sent as `X-API-KEY`. App **exits** if missing (headless) or refuses to build the module app (web). Create one in the UniFi console under **Settings → Control Plane → Integrations / API**. |
| `UNIFI_SITE`      | no       | `default`                   | UniFi site name. Most single-site setups use `default`. |
| `CHECK_INTERVAL`  | no       | `60`                        | Seconds between rule-engine ticks (poll interval). `.env.example` suggests `30`. |
| `ALLOWED_IPHONES` | no       | *(empty)*                   | Comma-separated allow-list of MAC addresses (lowercased) exempt from iPhone Guard. Example: `00:11:22:33:44:55,66:77:88:99:aa:bb`. Seeded into `state.json` **once** — after that the persisted allow-list (editable in the UI) wins. |
| `DRY_RUN`         | no       | `true`                      | `true` = evaluate rules but fire nothing (safe observe mode). Any value other than `false` is treated as `true`. **Note:** manual actions from the web UI bypass `DRY_RUN`; only the polling loop honors it. |
| `NOTIFY_WEBHOOK`  | no       | *(empty)*                   | Optional webhook URL for notifications. Empty = notifications disabled. |
| `BLOCK_TTL_DAYS`  | no       | `7`                         | Default for the Blocked extension's `ttl_days` setting. Blocks on **randomized** MACs are lifted (`unblock-sta`), the client is forgotten on the controller (`forget-sta`, skipped while it is online) and dropped from state after this many days, at most 10 per tick. Hardware MACs and external blocks (made in UniFi) never expire. `0` = never. Only the default: once changed in the Blocked tab, the saved value wins. An older image falls back to this env value. |
| `UI_PASSWORD`     | web only | —                           | Password for the web dashboard (HTTP Basic Auth, password-only — username ignored). If unset, protected endpoints return **503**. **The app refuses to start** with a well-known default (`change_me`, …) or fewer than 12 characters. After 5 failed logins an address gets 429 for up to 5 minutes. |
| `RULES_PATH`      | no       | `rules.yml`                 | Path to the YAML rules file. |
| `STATE_PATH`      | no       | `state.json`                | Path to the persisted state file. Mount as a volume to survive restarts. |
| `SIGNATURES_PATH` | no       | `signatures.yml` next to `STATE_PATH` | Optional Self-Hosted override table, merged over the built-in one. |

| `UNIFI_VERIFY_TLS` | no     | `false`                     | `false`, `true`, or a path to the controller's certificate / CA bundle. Default is off because UniFi ships a self-signed cert, which lets a LAN man-in-the-middle steal `UNIFI_TOKEN`; a startup warning says so. Export the controller's certificate and set the path. |
| `BIND_ADDR`       | no       | `0.0.0.0`                   | docker compose only: host address the dashboard port binds to. |

> **Security:** `UNIFI_TOKEN` and `UI_PASSWORD` are secrets — keep `.env` out of
> version control (it is gitignored). The dashboard speaks plain HTTP with Basic
> auth: bind it to a LAN address (`BIND_ADDR`) or put a TLS reverse proxy in
> front. The container runs as uid 10001 (`chown 10001 data` once, or set
> `APP_UID=0`). htmx is vendored, so the page loads nothing from third parties.

---

## Rules

### YAML rules (`rules.yml`)

Run by the **Rules** extension. Each rule is a `match` (all conditions AND'd)
plus an optional time `when`, an action `do`, an optional `else` action for when
the window is inactive, and an optional `notify` flag. YAML rules have no
editable params.

```yaml
rules:
  - name: example-kids-curfew
    match:
      mac: "aa:bb:cc:dd:ee:ff"     # match fields compared against client attrs
    when:
      time_between: ["22:00", "07:00"]   # window may wrap past midnight
    do: block                      # action when matched + window active
    else: unblock                  # action when matched but window inactive
    notify: true                   # also emit a notify action
```

- `do` / `else` / verbs: `block`, `unblock`, `kick`, `notify`, `report`.
- `when.time_between: [start, end]` — `HH:MM` 24h. Omit `when` to always apply.
- Omit `else` to do nothing outside the window.
- Rules only unblock what they blocked themselves (all YAML rules share
  `by="rules"`), so a curfew's `else: unblock` never lifts a manual block or an
  iPhone Guard block.

### iPhone Guard (`iphone-guard`)

An extension, not a YAML rule. Blocks any client identified as an iPhone unless
its MAC is in the `allowed_iphones` setting (seeded from `ALLOWED_IPHONES`,
editable on its tab or via `PUT /api/allowed`). A randomized MAC alone is not a
signal. Emits a `report`, a `block` and a `notify` per detection. A device you
released by hand in UniFi is left alone until you click Clear on the Blocked
tab.

### Self-Hosted (`self-hosted`)

Finds services on devices Web Ports has found open ports on, and names them from
what they say about themselves: an app-specific endpoint (certain), the page
title or `Server` header (likely). Hostname and default port only count as
support for another signal (a device runs many services, and port 9000 is not
always Portainer); on their own a port shows as a hint in the Why column. Two
agreeing signals raise the confidence one level. Your own label (a row's Label box, keyed by MAC) always
wins. Hosts are grouped with the Clients group rules.

Only suspected servers are listed, so printers and cameras serving port 80 stay out.
A device is scanned if it is pinned (Clients row button **Mark as server**), has a
Docker/VM MAC, is wired and named, or already shows a non-generic port; it is
*listed* if it is pinned, has a Docker/VM MAC, or has a port other than
80/443/8080/8443 open. The **Never treat as servers** setting (vendor/name words,
default covers cameras, printers, doorbells) excludes devices unless you pinned them.

Add or change services in `signatures.yml` next to `state.json` (or at
`SIGNATURES_PATH`). Entries merge into the built-in table by `name`; a bad entry is
skipped with a log line:

```yaml
- name: My Wiki
  ports: [[3456, http]]
  title: 'my wiki'
  hostname: 'wiki'
  endpoint: {path: /api/ping, contains: pong}   # optional
```

### Extension settings

An extension declares its settings as `Field`s (see the contract above). Values
live in `state.json` under `extensions.<id>` and are edited on the extension's
tab or via `PUT /x/{ext}/settings`. Legacy `state.json` files (`rule_params`,
`rule_flags`, `named_lists`, `settings.block_ttl_days`) are migrated
automatically; the first save that changes the file's shape writes a one-time
backup at `<state>.pre-extensions`.

### Action verbs

Extensions return `Action(verb, mac, message)` objects. The engine applies each:

| Verb      | Effect | UniFi call | Honors `DRY_RUN` |
|-----------|--------|:----------:|:----------------:|
| `block`   | Block the MAC (dedup: skips if already blocked). | `block-sta` | yes → logs `would_block` |
| `unblock` | Unblock the MAC (skips if not blocked). | `unblock-sta` | yes → logs `would_unblock` |
| `kick`    | Disconnect the MAC once this tick. | `kick-sta` | yes → logs `would_kick` |
| `notify`  | Send `message` to `NOTIFY_WEBHOOK`. Fire-and-forget, no reply captured. | — | n/a |
| `report`  | **Log-only.** Writes `message` to the emitting extension's log. No UniFi call, no webhook. Always logged, even in dry-run. | — | no (always logs) |

Every log entry is stamped with the extension (`ext`) and rule that produced it;
manual dashboard actions are tagged `manual` (kicks log `ext="clients"`). The
**Activity** tab shows all entries with extension and device filters.

---

## Web routes

Every route requires authentication except `GET /healthz` (a bare liveness probe).
The dashboard, every `/api/*` route and all mutating routes require HTTP Basic Auth (`UI_PASSWORD`, any
username; 503 when unset). Gating the dashboard makes the browser cache
credentials so HTMX mutations carry them.

**`/api/*` is the stable contract** (JSON shapes are frozen; the Docker
healthcheck uses the public `/healthz`). **Every other route is internal** and
may change.

### Stable: `/api/*` (`app/web/api_compat.py`)

| Method | Path                    | Auth | Description |
|--------|-------------------------|:----:|-------------|
| GET    | `/api/clients`          | ✔    | Connected clients + `blocked` flag. |
| GET    | `/api/rules`            | ✔    | Rules with `enabled` and `kind` (`yaml`/`code`; iPhone Guard is listed as `iphone-guard`). |
| PATCH  | `/api/rules/{name}`     | ✔    | Body `{"enabled": bool}` — toggle a rule or extension. The old name `iphone_guard` is still accepted. |
| PUT    | `/api/rules/{name}/params` | ✔ | Body `{"key": ..., "value": ...}` — set a param. 404 unknown rule; YAML rules reject every key (400). |
| GET    | `/api/log`              | ✔    | Recent action-log entries (last 100). |
| POST   | `/api/action`           | ✔    | Body `{"verb": "block\|unblock\|kick", "mac": "..."}` — manual action (400 without a MAC). |
| GET    | `/api/engine/status`    | ✔    | `{"running": bool, "interval": int}`. |
| POST   | `/api/engine/start`     | ✔    | Resume the rules (the snapshot always polls). |
| POST   | `/api/engine/stop`      | ✔    | Pause the rules. |
| POST   | `/api/engine/restart`   | ✔    | Pause then resume with the configured interval. |
| GET    | `/api/blocked`          | ✔    | `{"block_ttl_days", "blocked": [...]}` — blocks in force. |
| PUT    | `/api/settings/block_ttl` | ✔  | Body `{"days": n}` — the Blocked extension's `ttl_days`. |
| GET/PUT| `/api/allowed`          | ✔    | The iPhone Guard allow-list (`{"macs": [...]}` on PUT). |

### Internal

| Method | Path                    | Auth | Description |
|--------|-------------------------|:----:|-------------|
| GET    | `/`                     | ✔    | HTMX dashboard. |
| GET    | `/x/{ext}/tab`          | ✔    | An extension's tab (404 unknown, disabled or tab-less). |
| POST   | `/x/{ext}/cmd/{command}`| ✔    | Run an extension command (JSON or form body; 404 unknown command, 400 bad input). |
| PUT    | `/x/{ext}/settings`     | ✔    | Body `{"key": ..., "value": ...}` — set one extension setting (404 unknown key, 400 bad value). |
| PUT    | `/ext/{ext}/enabled`    | ✔    | Body `{"enabled": bool}` — switch an extension (400 for core ones). |
| GET    | `/partials/activity`, `/partials/settings` | ✔ | Activity and Settings tabs. |
| PUT    | `/ui/view/{view}`       | ✔    | Save a view's sort / grouping / filter (`UiState`). |
| PUT    | `/ui/tab`               | ✔    | Remember the active tab. |
| POST   | `/ui/pins`              | ✔    | Pin or unpin an item (`{"ref": "<ext>/<key>"}`). |
| GET    | `/static/...`, `/static/x/{ext}/ext.css` | — | Dashboard assets and extension CSS. |

All dashboard panels poll every 10 seconds.

---

## Deploy

Live deployment is a Docker container on a FriendlyWrt box. The image is built
on the box (tar the repo to `/opt/unifi-watchdog/src`,
`docker build -t unifi-watchdog:latest .`), then `/opt/unifi-watchdog/deploy.sh` (it lives on the box, not in this repo) recreates the
container and waits for the healthcheck. Before deploying, tag the running
image as `unifi-watchdog:prev-<date>` so you can roll back. Because the state
file's shape changes on the first save after an upgrade, roll back by restoring
`<state>.pre-extensions` together with the `prev` image. See
`docs/RELEASE-NOTES.md`.

---

## Development

```bash
pip install -r requirements-dev.txt
pytest -q            # full suite
```

Layout:

```
app/
  main.py               # headless entrypoint + build_host() factory
  unifi_client.py       # UniFi REST wrapper
  engine.py             # tick loop / action application
  state.py              # JSON-persisted state
  state_migrate.py      # old state.json shapes -> current
  notifier.py           # webhook notifications
  service_probe.py      # web-port prober (Web Ports)
  core/                 # host, runner, snapshot, remote_blocked, ui_state, rows, presence
  rules/                # Action/Context, YAML rule loader and implementation
  extensions/
    base.py             # the Extension contract
    registry.py         # discovery via make(deps)
    <name>/             # clients, blocked, rules, iphone_guard, web_ports, controller_health
      extension.py, templates/, static/ (optional)
  web/
    app.py              # wiring only
    routes_ext.py       # generic /x/{ext}/... routes, dashboard, partials
    routes_ui.py        # /ui/* view-state routes
    api_compat.py       # the stable /api/* routes
    templates/, static/ # Jinja2 base/dashboard/partials, dark-theme CSS
tests/                  # pytest suite
rules.yml               # declarative rules
```

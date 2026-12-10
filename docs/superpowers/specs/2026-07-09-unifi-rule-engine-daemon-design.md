# UniFi Rule Engine Daemon — Design

**Date:** 2026-07-09
**Status:** Approved (design), pending implementation plan

## Summary

A self-hosted daemon that polls a UniFi controller on an interval, evaluates a
set of rules against connected clients, and fires actions (block / unblock /
kick / notify) that the router UI cannot express — time-window curfews,
presence automation, data caps, unknown-device quarantine, and more.

Rules come in two forms that share one interface:

1. **Declarative YAML rules** — simple `match / when / do / else / notify` for
   common cases, editable without code.
2. **Pure-code Python rules** — arbitrary logic (regex, fingerprinting,
   stateful heuristics) for anything YAML can't express. The existing
   iPhone/randomized-MAC blocker becomes one of these.

A FastAPI web dashboard (single container, same process) provides full
visibility and control: live clients, rule management, action log, manual
controls, and allowed-list editing.

This design supersedes the original single-purpose `watchdog.py`; that logic is
preserved as a code rule (`iphone_guard`).

## Goals

- Generic **condition → action** engine over the UniFi API.
- Do things the router UI can't: schedules, presence, thresholds, conditional
  automation, notifications.
- Both YAML and pure-code rules, treated uniformly by the engine.
- Full web dashboard for observability + control.
- Safe by default: dry-run, reversible actions, authenticated UI.

## Non-Goals (YAGNI)

- No multi-controller / multi-site fan-out (single controller, single site).
- No user accounts / RBAC — one shared UI password.
- No cloud, no external DB — JSON state file on disk.
- No rule OR-logic in v1 YAML (AND-only match); code rules cover complex logic.

## Architecture

Small units, one job each:

- **`unifi_client.py`** — thin UniFi API wrapper. Owns headers, URLs, TLS-verify.
  Methods: `get_clients()`, `block(mac)`, `unblock(mac)`, `kick(mac)`.
  Nothing else knows the API shape.
- **`engine.py`** — the loop. Each `CHECK_INTERVAL`: fetch clients once, run
  every rule, collect actions, dedup against state, dispatch, notify, persist,
  sleep. Runs as an async background task inside the FastAPI app.
- **`rules/`** — rule sources:
  - `rules.yml` — declarative rules, parsed into `YamlRule` objects.
  - `*.py` code rules — classes implementing the rule interface. Ships with
    `iphone_guard.py` (port of current blocker).
- **`notifier.py`** — outbound events. Webhook first; extensible to
  ntfy/telegram later.
- **`state.py`** — persisted JSON: blocked-set, per-day counters, rule
  enable/disable flags. Survives restart. Backs dedup and data-cap rules.
- **`web/`** — FastAPI app: REST API + Jinja/HTMX server-rendered dashboard.

```
┌─ container (uvicorn) ─────────────────────┐
│  FastAPI                                   │
│   ├─ background task: engine loop          │
│   ├─ REST API  /api/*                       │
│   └─ dashboard (Jinja + HTMX, no build)     │
│  shared on disk: rules.yml, state.json      │
└─────────────────────────────────────────────┘
        │ UniFi API  (unifi_client.py)
        ▼
   UniFi Controller
```

## Rule Interface

Every rule — YAML or code — obeys one contract:

```python
class Rule:
    name: str
    enabled: bool
    def evaluate(self, clients: list[dict], ctx: Context) -> list[Action]:
        ...
```

- `clients` — raw list from `get_clients()`, fetched **once per tick** and
  shared to all rules (no API hammering).
- `ctx` — helpers: `ctx.now`, `ctx.state` (persisted), `ctx.config`
  (env, allowed lists).
- returns `Action` objects — declarative intent, e.g. `Action("block", mac)`,
  `Action("notify", message)`. Rules decide *what*; the engine decides *how*.

`YamlRule` is a single class that interprets `match / when / do / else`.
Code rules are hand-written classes. The engine cannot tell them apart.

### YAML rule shape

```yaml
rules:
  - name: kids-tablet-curfew
    match:
      mac: "aa:bb:cc:dd:ee:ff"
    when:
      time_between: ["22:00", "07:00"]
    do: block
    else: unblock            # outside window, reverse

  - name: quarantine-unknown-iphones
    match:
      is_iphone: true
      mac_not_in: allowed_iphones
    do: block
    notify: true

  - name: guest-data-hog
    match:
      network: "Guest"
      rx_bytes_gt: 5_000_000_000
    do: kick
    notify: true
```

- `match` — client-field conditions, **AND'd**. Supported keys (v1):
  `mac`, `mac_not_in`, `network`, `is_iphone`, `is_randomized_mac`,
  `hostname`, `rx_bytes_gt`, `tx_bytes_gt`, `signal_lt`.
- `when` — optional time gate: `time_between: [start, end]` (wraps midnight).
- `do` / `else` — action verbs: `block`, `unblock`, `kick`.
- `notify` — emit event on fire.

## Data Flow (per tick)

```
fetch clients ─► for each enabled rule: evaluate(clients, ctx) ─► gather actions
  ─► dedup vs state (skip already-blocked / already-in-desired-state)
  ─► dispatch via unifi_client ─► notifier ─► persist state ─► sleep(interval)
```

**Dedup lives in the engine, not rules.** A rule may emit `block X` every tick;
the engine only fires when state actually changes. Rules stay
stateless-simple; the engine owns idempotency.

## Web Dashboard

Single container, single process. `uvicorn` serves FastAPI; the engine loop is
an async background task in the same app. UI and engine share `rules.yml` and
`state.json` on disk.

**Frontend:** vanilla JS + HTMX, server-rendered Jinja templates. No build
step, tiny image. Dark, dense, functional. Clients table auto-refreshes.

**API endpoints:**

| Endpoint | Purpose | Dashboard feature |
|---|---|---|
| `GET /api/clients` | live device list | clients table |
| `GET /api/rules` | list rules + enabled state | rule management |
| `POST /api/rules` | add rule | rule management |
| `PATCH /api/rules/{name}` | toggle / edit rule | rule management |
| `GET /api/log` | action history | action log |
| `POST /api/action` | manual block/unblock/kick | manual controls |
| `GET /api/allowed` | read whitelist | allowed-list editor |
| `PUT /api/allowed` | write whitelist | allowed-list editor |

**Sync:** engine writes action log + state each tick; UI polls `/api/*`.
Editing a rule in the UI writes `rules.yml`; the engine hot-reloads it on the
next tick.

## Safety & Error Handling

- **Dry-run** (`DRY_RUN=true`) — engine evaluates and logs "would block X" but
  fires nothing. **Default ON on first boot** so the operator observes before
  it acts.
- **UI auth** — dashboard can block the whole network. Minimum: shared password
  via `UI_PASSWORD` env; UI refuses to serve control endpoints unauthenticated.
- **API failures** — UniFi unreachable → log, skip tick, retry next interval;
  never crash the loop. Invalid token → loud, explicit error.
- **Reversibility** — every block undoable one-click from the UI; blocked-set
  persisted so a restart never loses track of what it blocked.

## Testing (TDD)

- `unifi_client` mocked — no live controller in tests.
- Rule evaluation is pure (`clients + ctx → actions`) — test `match / when / do`
  logic against fixture client lists.
- Engine dedup tested against fake state (block emitted twice → fires once).
- Web API tested with FastAPI `TestClient`; auth gate tested.

## Configuration (env)

| Var | Meaning | Default |
|---|---|---|
| `UNIFI_URL` | controller URL | `https://192.168.1.1:443` |
| `UNIFI_TOKEN` | API token (required) | — |
| `UNIFI_SITE` | site name | `default` |
| `CHECK_INTERVAL` | seconds between ticks | `60` |
| `ALLOWED_IPHONES` | whitelist MACs (csv) | empty |
| `DRY_RUN` | evaluate but don't act | `true` |
| `UI_PASSWORD` | dashboard password | — (required to enable control) |
| `NOTIFY_WEBHOOK` | webhook URL for notifications | empty |

## Build Order

1. **Engine core** — `unifi_client`, `state`, rule interface, `YamlRule`,
   `iphone_guard` code rule, engine loop, dry-run. Runs headless.
2. **Web dashboard** — FastAPI API + HTMX UI on top of the core.

Secrets stay in `.env` (gitignored); `.env.example` is the committed template.

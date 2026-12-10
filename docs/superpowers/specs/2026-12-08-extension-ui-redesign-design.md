# Extension-based UI redesign: design

Date: 2026-12-08
Status: implemented

## Intent

The dashboard grew feature by feature and is now hard to use: tabs show raw ids
(`iphone_guard`, `example-kids-curfew`), Clients is one unsorted table led by MAC,
13 of 55 live devices show as blank rows, nothing survives a refresh except the
active tab, and features like the web-port prober and block expiry are wired in
rather than switchable.

Reinstate the original idea: **every plugin is an extension with its own tab,
plus a few global tabs**, behind one unified interface so extensions can
contribute to each other's views. Make the UI efficient for its main job, which
the user described as *finding a device and reading its MAC and IP*.

## Goals

1. A single extension contract. Every feature (including Clients) is an
   extension; the web layer knows only the contract, never a specific extension.
2. Global Settings lists all extensions with on/off switches. **Core**
   extensions are locked on.
3. Clients tab built for lookup: search, sort, group (including by name-prefix
   group rules such as all `Reolink…` and all `shelly…` devices), readable values.
4. **All UI state persists on the server** (`state.json`), not in the browser,
   so every device sees the same layout.
5. **UniFi is the single source of truth for device data**: names are read from
   and written back to the controller; the Blocked list is UniFi's.
6. Consistent naming everywhere (see Naming conventions).
7. Clean code: small focused files, one folder per extension (see Code hygiene).

## Non-goals

- A JS framework, a Node build step, or a client-side SPA.
- Per-user layouts or multi-user auth changes (one shared layout; existing Basic
  auth unchanged).
- Editing YAML rule *definitions* from the UI (rules stay in `rules.yml`;
  the UI toggles them and shows them).
- Local device aliases. Names live only in UniFi.

## Anti-goals (would be a failure even if it works)

- The UI adding load to the controller. It is a UniFi Dream Router 7 measured
  today at load average ~35 and 88% memory, with API calls stalling up to 30s.
  Dashboard views must never trigger a controller call; a page open all day must
  cost the controller nothing extra.
- Any single file becoming a dumping ground (today `service.py` mixes engine
  control, rules, blocked list, allowed list; `app.py` has one route per partial).
- Fetching the full `rest/user` list on a hot path. It is the heaviest call on
  the controller and coincided with today's outage.
- A sort/filter that the 5–10s panel refresh silently resets.

## Constraints

- Stack stays: FastAPI + Jinja2 + htmx (CDN), pytest. Image is built on the
  FriendlyWrt box; no new build tooling.
- Controller access is via the existing API key against the legacy
  `/proxy/network/api/s/{site}/…` endpoints. Verified today: `stat/sta` (~133 KB,
  65 clients), `GET rest/user/{id}` (0.29s), `PUT rest/user/{id}` with
  `{"name": …}` **works** (a same-name write landed). `stat/event` and
  `stat/alarm` return 404 on Network 11.0.104.
- Expiry now also `forget-sta`s the client (commit 2af348c, from another
  session). Build on it; do not revert it.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Server-rendered Jinja + htmx; sort/group/filter applied **on the server** from the saved view state | Every refresh comes back already in the user's order, so persistence and polling cooperate. Builds on existing code and tests. Each sort click is a round-trip to the daemon (local, cheap, never the controller). |
| B | JSON API + Alpine.js front end, sorting in the browser | Snappier, but logic split between Python and JS per extension; UI tests rewritten. |
| C | React/Svelte SPA with a build step | Adds Node to the on-box build; overkill for a one-person dashboard. |

The user chose **A**, conditional on clean, small files.

## Architecture

### 1. Client snapshot (one controller read per tick)

A `ClientSnapshot` owned by the service holds the latest `stat/sta` result,
`fetched_at`, and the last error.

- Refreshed by its **own fetch loop** at `CHECK_INTERVAL` (deployed: 30s), and
  the engine tick consumes the latest snapshot rather than fetching. Single-flight:
  one fetch in flight. *(Builder-check call:)* Engine Stop pauses rule actions
  only; device data keeps refreshing, so the Clients tab never freezes. There is
  no extra, faster interval for the UI: tab freshness = `CHECK_INTERVAL`.
- Every reader (engine rules, Clients tab, rule/extension tabs, `/api/clients`,
  presence) reads the snapshot. Nothing in the web layer calls the controller
  for reads.
- On failure: keep the previous data, mark it stale, back off (interval doubles
  per consecutive failure, capped at 5 min, resets on success). The UI shows
  "data from 2 min ago, controller not responding" instead of an empty table.
- Writes (block, unblock, kick, rename) still go straight to the controller.

### 2. Extension contract

`app/extensions/base.py` defines `Extension`. An extension declares only what it
uses; everything is optional except identity.

| Member | Purpose |
|---|---|
| `id` | kebab-case, stable, used in URLs and state (`iphone-guard`) |
| `name`, `description` | Title Case display name, one-line description |
| `core: bool` | locked on in Global Settings |
| `settings: list[Field]` | typed fields (`mac_list`, `number`, `text`, `bool`), replacing today's `PARAMS`; rendered generically, stored under `state.extensions[id].settings` |
| `tab` | template name + `tab_context(svc) -> dict`; omit for extensions without a tab |
| `client_columns()` | extra columns for the Clients table: `{key, label, sortable, render(client) / template}` |
| `row_actions(client)` | buttons on a client row: `{label, verb, confirm?}` handled by the extension's `act(verb, mac)` |
| `badges(client)` | short tags on a client (`allowed iPhone`, `randomized MAC`) |
| `tick(snapshot, ctx) -> [Action]` | engine work, replaces `Rule.evaluate` |
| `watches(ctx)` | presence-tracked MACs (as today) |

Contracts are **declarative contributions only**. Extensions never import or
call each other. A disabled extension contributes nothing (no tab, no column, no
action, no tick) and keeps its saved settings for when it is re-enabled.

A registry (`app/extensions/registry.py`) discovers extensions by package
(`app/extensions/*/`), the same way `load_code_rules` does today.

### 3. The extensions

| id | Name | Core | Tab | Contributes |
|---|---|---|---|---|
| `clients` | Clients | yes | device table | owns the table, search, sort, group, rename |
| `blocked` | Blocked | yes | blocked list + expiry setting + expiry log | "Blocked"/"Expires" columns, Block/Unblock actions, `blocked` badge, expiry in tick |
| `rules` | Rules | no | list of YAML rules | runs every enabled YAML rule in tick; "Rules" column? (builder's call) |
| `iphone-guard` | iPhone Guard | no | settings, watched devices, log | "Allow" row action on iPhones, `allowed iPhone` badge |
| `web-ports` | Web Ports | no | (none, or a small settings tab for ports) | "Web" column + IP link; turning it off stops probing |

Global (not extensions, always present): **Activity** (merged log) and
**⚙ Settings**.

Tab bar: `Clients · Blocked · Rules · iPhone Guard · [pinned…] · Activity · ⚙ Settings`.

### 4. Clients tab

- **Rows**: devices online now (the fresh snapshot). A **Show offline** toggle
  (persisted) adds offline devices UniFi remembers, including blocked ones,
  from the slow cached list (§7), dimmed and labelled "as of HH:MM". Rename,
  Unblock and Allow work on those rows too; `user_id` for offline rows comes
  from that list. Until step 6 ships, the toggle is hidden.
- **Columns**, default order: Name · IP · MAC · then extension columns
  (Web, Blocked, …) · Network · Traffic · Signal · Actions. A column picker
  shows/hides columns; the choice persists.
- **Display name**: UniFi `name` → `hostname` → vendor (`oui`) → MAC. Anything
  but a real UniFi name is shown dimmed with a ✎ (rename) button.
- **IP and MAC** have click-to-copy.
- **Readable values**: bytes as KB/MB/GB, signal as a strength label, status as
  a chip, not `yes/no`.
- **Search** (filters as you type, debounced): name, hostname, IP, MAC, vendor.
- **Sort** by any sortable column header, asc/desc. IPs sort numerically,
  traffic by bytes, names case-insensitively. Sort applies within groups.
- **Group by**: none · network · status (online / blocked) · **group rules**.
  Groups are collapsible; collapsed state persists. Group headers show a count.

### 5. Group rules (name-prefix grouping)

Driven by live data: most devices have no UniFi name, only a hostname; all 13
Shellys are `shelly<model>-<id>` (`shellyplus1pm-…`, `shellyswitch25-…`,
`shelly_rgbw2`), so splitting on the first separator would give one group per
model. Reolink's doorbell is named "Video Doorbell PoE" and only its vendor says
Reolink.

- A group rule = `{name, prefixes: [...], vendors: [...]}`. A client matches if
  its display name **or** hostname starts with any prefix (case-insensitive), or
  its `oui` contains any vendor string. First matching rule wins (rule order is
  editable). Unmatched go to **Other**.
  - Example: `Shelly = prefixes [shelly]`; `Reolink = prefixes [reolink], vendors [Reolink]`.
- **Suggestions**: the UI offers one-click "add group" for leading strings shared
  by ≥ 2 devices not already grouped (live data would suggest `shelly` ×13,
  `reolink` ×2, `s2pmg3` ×2, `ac-` ×2). Suggestions never create groups by
  themselves. Exact suggestion algorithm is the builder's call.
- Group rules live in server state and are edited on the Clients tab (a small
  "Groups" panel), not in Global Settings.

### 6. Rename (writes to UniFi)

- ✎ on a row → inline text field → `PUT rest/user/{user_id}` with `{"name": …}`.
  `user_id` comes from the `stat/sta` row. Empty name clears it.
- Shows "saving…" until the controller answers; on success the row updates
  immediately (patch the snapshot locally, the next tick confirms). On failure
  or timeout, show the error and keep the typed text for retry. Timeout 30s.
- Grouping re-applies on the new name, so naming `Video Doorbell PoE` →
  `Reolink Doorbell` moves it into Reolink.
- No local alias is ever stored.

### 7. Blocked: UniFi's list, annotated

- The list is **UniFi's blocked clients**. This daemon stores only annotations
  for blocks it made itself: `{mac: {since, by}}` where `by` is an extension id
  or `manual`. (Migrate the existing `blocked`/`blocked_at` into this shape with
  `by: "unknown"`.)
- Rows show: name · MAC · type (randomized/hardware) · **blocked by** (extension
  name, `Manual`, or `UniFi / external`) · since · expires.
- Expiry acts only on blocks with a daemon annotation (as today, plus the
  uncommitted `forget-sta`). External blocks never expire.
- If UniFi says a daemon-blocked device is no longer blocked (someone unblocked
  it by hand in UniFi), the annotation becomes **`released manually`**: the
  daemon will not re-block that MAC (iPhone Guard and rules skip it) until the
  user clears the flag on the Blocked tab. A manual unblock is a decision.
  A manual unblock from the dashboard also counts as released manually; the
  Blocked tab offers Re-block.
- **Rules only unblock what they blocked.** A rule's `unblock` / `else: unblock`
  acts only on MACs with a daemon annotation; "UniFi / external" blocks are
  never released by the daemon (expiry included).
- **Engine decisions** ("already blocked?") read the daemon's annotations plus
  the `blocked` flag on fresh `stat/sta` rows, never the slow cached list, so
  rules never act on 15-minute-old data.
- **Source of UniFi's blocked list**: blocked devices are usually offline, so
  `stat/sta` does not include them. The only verified source is the full
  `rest/user` list, the call that stalled today. The builder must first look for
  a light endpoint (e.g. a filtered `rest/user` query, `stat/alluser` with a
  short `within`, or the integration API's client list) and measure it. If only
  the full list works, fetch it at most every 15 min, 60s timeout,
  single-flight, never at startup in a burst, and show "as of" on the tab.
- **Measured (2026-12-08, from the box, controller healthy: `stat/sta` 0.33s,
  load 10, mem 86%)**:
  - **Chosen:** `POST stat/alluser` with `{"type": "blocked", "conn": "all"}`.
    It returned 200 in 0.8s, and 0.21s on a repeat. It returned 18 rows, every
    row `blocked: true`. All 3 daemon-blocked MACs from `state.json` were
    present.
  - Fields on every row: `_id` (the `rest/user` id, used for rename), `mac`,
    `blocked`, `oui`, `last_seen`, `last_ip`, `first_seen`,
    `last_connection_network_name`, `is_wired`.
  - Partial fields: `hostname` (9 of 18 rows). `name` appears only when an
    alias is set (0 of 18 today).
  - **Rejected:** the integration API
    (`/proxy/network/integration/v1/sites/{id}/clients`). It took 0.93s and
    returned only the 74 online clients, with no blocked flag and none of the
    blocked devices.
  - **Not probed:** `GET rest/user?blocked=true`. If the controller ignores the
    filter, it becomes the full-list call that stalled the controller. The
    chosen endpoint made it unnecessary.
  - **Ruling for Task 16:** `get_blocked_checked()` posts to `stat/alluser`
    with timeout 60 and single-flight. It refreshes every 2 min and once right
    after a manual block or unblock. It is not part of the startup burst:
    first fetch ≥10s after start; health first poll after 60s; both pause
    while stat/sta is failing (3 failures in a row). The runner kicks it only
    after that step's `stat/sta` fetch, never alongside it. It keeps
    the last good list on failure and shows "as of" on the tab. The full
    `rest/user` fallback is not implemented.

### 8. Rules tab and pins

- One **Rules** extension shows all YAML rules as a sortable table: name, what
  it matches (shown as device names where the MAC is known), schedule, action,
  on/off switch, last fired. Rule names can be grouped by prefix like devices.
  Clicking a row expands its spec and its own log.
- Turning the Rules extension off stops all YAML rules; each rule also has its
  own switch (existing `rule_flags`, kept).
- **Pins**: a ☆ on a rule (or any extension tab) gives it its own tab in the bar.
  Pins persist in server state.

### 9. Activity tab (global)

Merged log of all extensions, newest first, filterable by extension and by
device, with human wording: "Blocked by iPhone Guard", "Would block (dry run)",
"Block expired, client forgotten". Raw verbs stay in `state.json`; a single
verb → label map does the wording.

### 10. Global Settings

- **Extensions** table: switch, name, `core 🔒` marker, description, short
  status (e.g. "3 rules", "13 iPhones watched").
- **Engine**: running/stopped, interval, dry-run mode (read-only display),
  Start/Stop/Restart.
- **Controller**: last successful fetch, consecutive failures, current backoff.

### 11. Persisted UI state

New `state.json` key `ui`, written immediately on change (no Save button),
last write wins:

```json
"ui": {
  "active_tab": "clients",
  "pins": ["rules/kids-curfew"],
  "views": {
    "clients": {"sort": "name", "dir": "asc", "group_by": "group_rules",
                "filter": "", "collapsed": ["Other"], "columns": ["name","ip","mac","web"]},
    "rules":   {"sort": "name", "dir": "asc", "group_by": "prefix", "collapsed": []}
  },
  "group_rules": [{"name": "Shelly", "prefixes": ["shelly"], "vendors": []}]
}
```

Extension enable flags live in `state.extensions[id].enabled`. Existing
`rule_flags` and `rule_params.iphone_guard` migrate on load (as today's state
migrations do).

Polling: a panel polls only while visible **and** while `document.hidden` is
false. Since panels read the snapshot, the Clients panel can poll every 10s
without touching the controller. Polling is suspended while the user is typing
(existing `isEditing()` guard).

### 12. Controller Health extension (added 2026-12-08 at the user's request)

Why: today's diagnosis found the UDR7 at load ~35 and 88% memory with API calls
stalling, and nothing in the UI showed it. The user asked for a "controller
monitoring" script showing how healthy the controller is.

- Extension `controller-health`, "Controller Health", not core, `order=60`,
  own tab. Switching it off stops all of its controller reads.
- **Sources (read-only, light):**
  - *Free:* every snapshot fetch already happens; record its duration and
    ok/fail. No extra request.
  - *Every `poll_minutes` (setting, default 5, min 2):* one `stat/device`
    (gateway entry only is used: CPU %, memory %, load average 1/5/15, uptime)
    and one `stat/health` (subsystem statuses: wan / lan / wlan / www). Both
    single-flight, 45s timeout, on a background thread so nothing waits on
    them. The first poll runs 60s after start, and polls pause while stat/sta
    is failing (the verdict still comes from the fetch timings). Measured
    today: `stat/device` 0.5s / 125 KB, `stat/health` 0.6s.
- **History** in memory only (no `state.json` writes): 24 h of poll samples
  (288 at 5 min) and the last 120 fetch timings. Lost on restart; acceptable.
- **Verdict** shown as a chip with its reason:
  - *Unhealthy*: last 3 snapshot fetches failed, or load1 ≥ 16, or memory ≥ 95%.
  - *Strained*: any fetch failed in the last 10, or p95 fetch time ≥ 5 s, or
    load1 ≥ 8, or memory ≥ 85%.
  - *Healthy* otherwise; *Unknown* before the first data.
  - A gateway sample older than 3 poll intervals is ignored by the verdict;
    the tab labels it "sample from HH:MM (stale)".
  (Thresholds are constants, tuned for a 4-core UDR7; the builder's call to
  expose them later.)
- **Tab:** verdict chip + reason; cards for CPU, memory, load 1/5/15, uptime,
  fetch time (last and p95 over the last hour), fetch failures; subsystem
  status table; three server-rendered inline-SVG sparklines (load1, memory %,
  fetch time) over the retained history.
- **Activity:** a verdict change logs `health_changed` (ext
  `controller-health`), labelled "Controller health: <verdict>".
- **Notify:** setting `notify_on_unhealthy` (bool, default off) sends one
  webhook message when the verdict becomes Unhealthy, and one when it recovers.
- Contract addition: `Extension.on_step(host) -> None` (default no-op), called
  by the runner for every enabled extension after each snapshot refresh,
  whether or not rules are paused. Used to schedule the polls (and usable by
  the remote-blocked cache).

## Naming conventions

| Thing | Convention | Example |
|---|---|---|
| Extension id, URL segment, state key | kebab-case | `iphone-guard`, `/x/iphone-guard/…` |
| Displayed extension/tab name | Title Case | iPhone Guard |
| Locked extension | name + `core 🔒` | Clients core 🔒 |
| Column headers | short Title Case nouns | Name, IP, MAC, Web, Blocked By |
| Log wording | "<Past-tense verb> by <Extension>" | Blocked by iPhone Guard |
| Python modules | snake_case, one concept per file | `app/extensions/iphone_guard/extension.py` |

The existing `iphone_guard` rule name maps to id `iphone-guard`; old URL hashes
fall back to the Clients tab.

## Code hygiene (hard requirement)

- **One folder per extension**:
  `app/extensions/<name>/{__init__.py, extension.py, templates/*.html}` and
  optional `static/*.css`. Extension logic, templates and styles live together.
- **Generic web layer**: routes are by contract, not by feature
  (`GET /x/{ext}/tab`, `POST /x/{ext}/action`, `PUT /x/{ext}/settings`,
  `PUT /ui/view/{view}`). Adding an extension adds **no** route code.
- **File size**: aim ≤ 200 lines, hard limit 300, for Python and templates.
  Split by concept before exceeding it.
- **Existing `/api/*` routes stay** as one thin compatibility module
  (`app/web/api_compat.py`) that delegates to the new services. The Dockerfile
  healthcheck uses `/api/engine/status` and the README documents the rest as a
  public API. *(Builder-check call.)* The no-new-routes rule applies to
  extensions, not to this frozen module.
- `service.py` is broken up by concern (engine control, snapshot, blocked,
  extensions, UI state) into small modules; no "god" service.
- Shared table rendering (sortable header, group header, empty state) is one
  set of Jinja macros reused by Clients, Blocked, Rules, Activity.
- Every extension has its own test file; the web layer is tested against a fake
  extension so it does not depend on real ones.

## Suggested delivery order (each step shippable)

1. Client snapshot + backoff (no visible change; immediately reduces controller load).
2. Extension contract + registry; move iPhone Guard, Web Ports, Blocked,
   YAML rules behind it; Global Settings extensions table; naming.
3. Persisted UI state + Clients tab search / sort / group / columns.
4. Group rules + suggestions.
5. Rename via UniFi.
6. Blocked list sourced from UniFi (after endpoint measurement).
7. Rules tab + pins; Activity tab.

## Left to the builder

- Exact suggestion algorithm for group prefixes, debounce timing, icon choices.
- Whether Rules contributes a Clients column.
- Exact CSS; keep the current dark monospace look.
- How the `Field` types render, as long as they cover today's `mac_list` and the
  TTL number.
- Concrete module split inside each step, within the file-size rule.

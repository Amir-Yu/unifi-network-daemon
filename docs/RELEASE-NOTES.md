# Release notes

## Extension UI redesign

The daemon is now a set of extensions (Clients, Blocked, Rules, iPhone Guard,
Web Ports, Controller Health) behind a redesigned dashboard. Existing `/api/*`
routes and JSON shapes are unchanged. See the README for the architecture and
`docs/superpowers/specs/2026-12-08-extension-ui-redesign-design.md` for the
design.

### Upgrading and rolling back

- State migration is idempotent. On the first save that changes the file's
  shape it writes a one-time backup at `<state>.pre-extensions`. To roll back,
  restore that backup together with the old image `unifi-watchdog:prev-*`.
  - Rolling back loses the presence history, so iPhone Guard will see a burst of
    "connected" events.
  - On a roll-forward after a rollback, the TTL `setdefault` can keep a stale
    `ttl_days`.
- The TTL setting moved from `settings.block_ttl_days` to
  `extensions.blocked.settings.ttl_days`. `BLOCK_TTL_DAYS` in the environment is
  now only the default. An older image falls back to the env value.

### Renames

- The rule and extension id `iphone_guard` is now `iphone-guard`. This affects
  `/api/rules`, the tab hash, and the notification text ("iPhone Guard
  blocked"). `PATCH /api/rules/iphone_guard` is still accepted.
- `/partials/log` became `/partials/activity`. `/partials/*` and the other
  non-`/api` routes are internal and not part of the stable contract.

### Who blocked a device

- Each block records who made it: an extension, `manual`, or `unknown` (blocks
  that existed before the upgrade, shown as "Daemon (before upgrade)").
- A manual unblock done in UniFi shows as "Released manually". The daemon will
  not block that device again until you click Clear on the Blocked tab.
- A manual unblock from the dashboard also counts as released manually: no
  automation (iPhone Guard, rules) blocks the device again. Unblocking a block
  made only in UniFi records it as a manual block, released. The "Released
  manually" section on the Blocked tab offers Re-block (a manual block now)
  and Clear (let automations manage it again). A failed unblock changes
  nothing. Unblocking a MAC that UniFi never blocked records nothing.
- `/api/action unblock` now also marks the device "Released manually", the same
  as the dashboard.
- Rules only unblock what they blocked themselves: the block's `by` must match
  the rule's own extension, or be `unknown`. All YAML rules share `by="rules"`.
- A curfew's `else: unblock` no longer lifts a manual block or an iPhone Guard
  block.
- External blocks (made in UniFi) never expire through the daemon.
- Manual kicks now log `ext="clients"`. Manual block and unblock stamp
  `by="manual"`.

### Blocked tab

- It reads UniFi's blocked list from `POST stat/alluser {"type":"blocked","conn":"all"}`,
  refreshed every 2 minutes and right after a manual block or unblock. First
  fetch ≥10s after start; health first poll after 60s; both pause while
  stat/sta is failing.
- Known gap: if you unblock the last blocked device manually in UniFi while it
  is offline, an empty list is treated as suspicious. The daemon's record stays
  until you act or the TTL expires. A device that is online is still detected.
- Offline rows usually show no "Allow" button, because `stat/alluser` does not
  include the device fingerprint.

### Other changes

- Mutating `/api` routes (including the bodiless `/api/engine/start`, `stop`
  and `restart`) now refuse cross-site browser posts with 403, the same as the
  form routes. A request passes with `HX-Request: true`, a JSON content type,
  or no `Sec-Fetch-Site` (curl and scripts) or `same-origin`.
- All dashboard panels poll every 10 seconds.
- `/api/rules/{yaml}/params` rejects every key, because YAML rules have no
  editable params.
- The extension static mount serves each extension's whole folder, even while
  the extension is disabled.
- Controller Health is on by default. It makes one `stat/device` and one
  `stat/health` call every 5 minutes (minimum 2), the first one 60s after
  start, and none while stat/sta is failing. Notifications are off by
  default. History is kept in memory only, so it resets on restart.

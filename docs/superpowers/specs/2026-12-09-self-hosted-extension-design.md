# Self-Hosted extension: design

Date: 2026-12-09. Status: draft, awaiting approval (revised: YAML signature table with user override).

## Intent

Home-lab devices (Docker containers with their own DHCP lease, NAS apps, VMs) show up in the Clients tab as bare IPs. Some have a useful hostname, some have none. The owner cannot tell which IP is Grafana, which is Jellyfin, and which of them live on the same Docker host.

A new extension, **Self-Hosted**, names the service behind each IP by looking at the service itself, then groups the IPs by the host that runs them.

## Goals

- For every client with an open web port, show a **service name** (e.g. "Jellyfin 10.8"), a **confidence** (certain / likely / guess), and **why** (which signal matched).
- Work when the hostname is missing or useless. Use the hostname as one more signal when it is present, never as the only one.
- Group services by Docker host using the **existing Clients group rules** (name prefix, vendor). No second grouping system.
- Let the owner **label** an unknown service once; the label is remembered and wins over any guess.
- Add `Service` and `Host` columns to Clients, contributed through the normal column mechanism.

## Non-goals

- Non-HTTP services (MQTT, databases, SSH banners). Possible later; the design must not block it.
- Discovering the Docker host itself, reading the Docker API, or reading reverse-proxy config.
- Scanning outside the LAN, or any scan of the controller.

## Anti-goals

- A second port scanner hammering every device. Fingerprinting only touches IPs where the Web Ports prober already found an open port.
- A wrong name shown with the same certainty as a right one. A guess must look like a guess.
- Blocking the Clients tab render on the network. Same rule as Web Ports: render from cache, fill in on the next refresh.

## Constraints

- Extensions are self-contained packages under `app/extensions/<id>/` discovered by the registry; this one is not core and can be switched off.
- Rendering reads only cached data. All network work runs in the background pool.
- Source files stay at or under 300 lines (enforced by `tests/test_file_sizes.py`), so the signature table is its own data file (YAML, below).
- Fingerprint requests are read-only GETs with a short timeout, a response size cap, and no credential sending. TLS verification is off for the probe only (self-signed certificates are the norm on a LAN); nothing from the response is executed or rendered unescaped.

## Approaches considered

- **A. Inside Web Ports.** Smallest change, but Web Ports is about "link to a UI"; grouping and labelling do not belong there.
- **B. New extension on top of Web Ports (chosen by the owner).** Reuses the prober's open-port hits and the extended-scan setting; own tab, own columns, can be turned off alone. Cost: it depends on Web Ports being on.
- **C. Standalone scanner.** No dependency and room for non-HTTP services, but a second scanner and a second port list to keep in step.

## Design

### Pipeline

1. **Web Ports** finds open ports per IP (unchanged).
2. **Self-Hosted** takes each `(ip, open ports)`, and in the background pool runs the fingerprint probes against each open port, then caches the result per `(ip, port)` with a TTL (default 1 hour, longer than the port TTL because identity rarely changes).
3. Per client, results are merged with hostname and any owner label into one **service record**.

If Web Ports is off, Self-Hosted shows an empty state saying it needs Web Ports.

### Signals, strongest first

| # | Signal | Confidence it gives |
|---|--------|---------------------|
| 1 | Owner label for this MAC (or IP when no MAC) | certain, always wins |
| 2 | Known-endpoint probe: a path whose JSON/body unmistakably identifies an app (Jellyfin `/System/Info/Public`, Plex `/identity`, Portainer `/api/system/status`, Home Assistant `/api/`, *arr `/api/v3/system/status`) | certain, includes version when returned |
| 3 | Favicon hash match against the table | likely |
| 4 | HTML `<title>` or `Server` header matches a table pattern | likely |
| 5 | TLS certificate subject/SAN matches a table pattern | likely |
| 6 | Hostname matches a table pattern (e.g. starts with `grafana`) | likely if it agrees with another signal, guess if alone |
| 7 | Default-port hint (8096 → Jellyfin) | guess |

Two or more agreeing signals raise one level. Disagreeing signals: the stronger one wins and the record notes the conflict. No match: "n/a", showing the raw title and port so the owner can label it.

### Signature table (YAML)

The table is data, not code: `app/extensions/self_hosted/signatures.yml`, loaded with the YAML library the repo already uses for `rules.yml`. YAML (not JSON) so each entry can carry comments.

Each entry: `name`, optional `ports` (default ports, with scheme), `endpoint` (path plus what in the response confirms it), `title` pattern, `favicon` hash, `cert` pattern, `hostname` pattern. All fields except `name` are optional.

It ships with about 40 common apps: Jellyfin, Plex, Emby, Sonarr, Radarr, Lidarr, Bazarr, Prowlarr, Overseerr, Portainer, Grafana, Prometheus, InfluxDB, Uptime Kuma, Home Assistant, Node-RED, n8n, Nginx Proxy Manager, Pi-hole, AdGuard Home, Syncthing, Nextcloud, Gitea, Proxmox, Synology DSM, Transmission, Deluge, qBittorrent, Audiobookshelf, Navidrome, Immich, Netdata, Cockpit, and similar.

**User override:** an optional `data/signatures.yml`, merged over the built-in file by `name` (same name replaces the entry, a new name adds one). This lets the owner add services on the deployed box without rebuilding the image. A malformed entry is skipped and logged with its position; it never stops the extension or the prober. A malformed file as a whole is ignored with one logged error and the built-in table is used.

**One port list:** the extended scan's ports are derived from the `ports` of every entry in the table, so there is no second list to keep in step. The basic scan stays a small fixed list in `service_probe.py`. The hard-coded `EXTENDED_PORTS` in `service_probe.py` is removed in favour of a list passed in by the extension. If Self-Hosted is off, Web Ports' extended scan falls back to a built-in copy of the table's ports, so its own toggle keeps working.

### Grouping

Each service record has a **host group**: the result of `match_group` from the Clients group rules on the client's name/hostname/vendor. The tab groups by that name; clients matching no rule go under "Ungrouped". The owner manages rules in the existing Clients groups panel, and the Clients tab already suggests prefixes for unnamed clusters. Nothing new to learn.

### Owner labels

A text field per row in the Self-Hosted tab ("Label this service"). Stored in extension state keyed by MAC (lowercase), falling back to IP if the client has no MAC. Clearing the field removes the label. Labels are shown with a "set by you" marker.

### UI

- **Self-Hosted tab:** a table grouped by host. Columns: Service, Confidence, Why, IP (linked to the service URL), Hostname/Name, Label. Unknown services sort first within a group so they get noticed. A settings section holds the probe on/off and TTL.
- **Clients tab:** two columns contributed via `client_columns`, `Service` and `Host`, both optional through the column picker.
- Confidence uses the existing chip style, text-labelled (not colour-only).

### Settings

- `fingerprint_ttl_minutes` (number, default 60, min 5).
- Labels live in extension state, not as a settings field.

### Data and failure behaviour

- Probe error, timeout, non-HTTP reply or oversize body: record "no fingerprint" for that port and retry after the TTL. Never raises into the render path.
- Response bodies are capped (64 KB) and only parsed for title/JSON, never stored whole.
- A device going offline keeps its cached record until TTL, then drops.

## Testing

Loader tests: built-in table parses, override merges by name, a bad entry is skipped with a log line, a bad file falls back to built-in, ports derive from the table. Unit tests with a fake prober/HTTP layer (the repo already forbids real network in tests via `test_no_network_guard`): signature matching per signal, confidence combination, conflict handling, label precedence, grouping via group rules, caching and TTL, background-only probing, empty state without Web Ports, column contribution to Clients, and HTML escaping of hostile titles.

## Decided by the owner

- Approach B: a new extension on top of Web Ports.
- Fingerprinting is the primary identification method; group rules provide host grouping.
- Hostnames are sometimes present and sometimes not, so both paths must work.

## My calls (please check)

- Confidence levels are three (certain / likely / guess); the owner did not specify.
- Labels keyed by MAC with IP fallback, so a container that gets a new IP keeps its label.
- Default fingerprint TTL of 60 minutes.
- Favicon hashing and TLS-certificate signals are included in v1; if they prove noisy they can be dropped without changing the design.
- Docker-host grouping reuses `match_group` as-is; no new rule fields.
- Override file location is `data/signatures.yml`, next to `state.json`; it is read at startup and on a refresh of the tab, not watched.

## Left to the builder

Exact request headers and timeouts, the hashing function for favicons, the record schema of `signatures.py`, the thread-pool size, and template/CSS details within the existing look.

## Revision after first live run (2026-12-09)

On the real LAN, hostname-only and port-only matches mislabelled devices (a device named HomeAssistant was named so on every open port; cameras on port 9000 became "Portainer"). Signals 6 and 7 are now supporting evidence only: the hostname counts only on a port the app uses, and a default port alone is shown as a hint in the Why column ("port 9000 is often Portainer") without naming the service. Shared or generic default ports (80, 443, 8080, 8443, or any port several apps claim) never count.

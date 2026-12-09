# Local observability (zero cost, no application changes)

Status: **configuration written, never run** (no container tooling on the development machine yet; see
`docs/deployment/windows-docker-setup.md`). Validate with `docker compose -f compose.yaml -f compose.observability.yaml config`
before the first start. The image tags were checked against the registries (see "Image tags" below) but never started.

## What it does

`compose.observability.yaml` adds three free, open-source containers to the local stack:

| Service | Role | Exposure |
|---|---|---|
| blackbox_exporter | Probes `api:8000/ready`, `api:8000/health`, `web:8080/` and `web:8080/api/ready` every 15 s | none |
| Prometheus | Stores the probe results for 7 days on a local volume; evaluates `deploy/observability/alerts.yml` | none (internal network only) |
| Grafana | Shows the data; datasource provisioned from `deploy/observability/grafana/provisioning/` | none itself; reached through the proxy below; admin password from `secrets/grafana_admin_password` |
| grafana-proxy | Static-config nginx that forwards `127.0.0.1:3000` to Grafana | `127.0.0.1:3000` only |

Create the Grafana password once, without printing it (the `secrets/` directory is git-ignored):

```
python -c "import secrets,pathlib; p=pathlib.Path('secrets/grafana_admin_password'); p.exists() or p.write_text(secrets.token_hex(16))"
```

Run it: `docker compose -f compose.yaml -f compose.observability.yaml up -d`, open `http://127.0.0.1:3000`, user `admin`.

## What you get, and what you do not

Available now, because the probes need nothing from the application: availability of `/ready` and `/health`, probe
latency (a stand-in for readiness latency, not request latency), web and proxy route health, and the four alerts in
`alerts.yml` (`NotReady`, `LivenessFailing`, `WebFailing`, `SlowReadiness`), which map to the "not ready" and
"latency" rows of `observability-design.md`. Without an Alertmanager they only show as firing; nothing pages.

**Not available**, because they need metrics from inside the application (a new runtime dependency that has not been
approved): request rate, error ratio, latency percentiles per route, pool usage, rate-limit refusals. Until then, use
the sanitized access log (`docker compose logs api`): each line holds the method, route template, status and
duration, and nothing else. No summarising script exists yet.

## Network note

Grafana, Prometheus and blackbox_exporter are on the `backend` network only. It is `internal` (no route to the
internet, and Docker cannot publish a port from it), so none of the three can reach the internet. The published
port belongs to `grafana-proxy`, a small nginx with a static configuration, no secrets and no data, which is the
only observability container on `edge`. Its port is bound to `127.0.0.1`, so it is not reachable from other machines.
Grafana also has update checks, analytics, the news feed, start-up plugin downloads and UI plugin installs switched
off, so it has nothing it needs to fetch.

What this trades: one more container, and one more hop. Compared with putting Grafana itself on `edge`, a flaw in
Grafana can no longer be used to make outbound connections from that container. The proxy forwards everything it is
given to Grafana, so Grafana's own login is still the access control; use the generated admin password.
These settings are unverified at runtime. At the first start, check that Grafana reaches `Prometheus` (Connections,
Data sources, "Save & test") and that the proxy answers on `http://127.0.0.1:3000/api/health`.

## Image tags

Checked on 2026-12-09 against the registries' public tag listings (Docker Hub, the official location of each
image) and, for Prometheus, the project's GitHub release list. The tags exist; nothing was pulled or run.

| Image | Previously | Now | Why |
|---|---|---|---|
| `prom/prometheus` | `v2.55.1` (Nov 2024) | `v3.16.0` | newest stable release; the 2.x line is old |
| `prom/blackbox-exporter` | `v0.25.0` (Apr 2024) | `v0.30.0` | newest release |
| `grafana/grafana-oss` | `11.3.0` (Oct 2024) | `13.0.2` | newest release line listed |
| `nginxinc/nginx-unprivileged` (proxy, and the web image in `deploy/web.Dockerfile`) | `1.27-alpine` | `1.30-alpine` | 1.27 is an old mainline; 1.30 is the current stable branch |

Not changed: `postgres:18`, `python:3.14-slim` and `node:26-slim` exist and are current. Tags move: after the first
successful run, record the image digests you tested (`docker image ls --digests`) and pin them. The configuration
files use only long-standing options, but newer major versions of Prometheus and Grafana can reject settings that
older ones accepted; `docker compose logs prometheus grafana` shows any such error at the first start.

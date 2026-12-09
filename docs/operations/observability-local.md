# Local observability (zero cost, no application changes)

Status: **configuration written, never run** (no container tooling on the development machine yet; see
`docs/deployment/windows-docker-setup.md`). Validate with `docker compose -f compose.yaml -f compose.observability.yaml config`
before the first start. Image tags in `compose.observability.yaml` must be checked against the projects' current releases.

## What it does

`compose.observability.yaml` adds three free, open-source containers to the local stack:

| Service | Role | Exposure |
|---|---|---|
| blackbox_exporter | Probes `api:8000/ready`, `api:8000/health`, `web:8080/` and `web:8080/api/ready` every 15 s | none |
| Prometheus | Stores the probe results for 7 days on a local volume; evaluates `deploy/observability/alerts.yml` | none (internal network only) |
| Grafana | Shows the data; datasource provisioned from `deploy/observability/grafana/provisioning/` | `127.0.0.1:3000`, admin password from `secrets/grafana_admin_password` |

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

Grafana is on both networks. The `backend` network is `internal` (no route out and no published ports), so Grafana
joins `edge` so that its published port works; it has update checks and analytics switched off. This means Grafana can
reach the internet in principle; the maintainer may prefer to drop `edge` and use `docker compose exec` plus
Prometheus' own API instead.

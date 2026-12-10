# Observability design (proposed)

Status: **design only**. Items marked *exists* are in the repository and tested; everything else is
proposed and needs the approvals listed at the end.

## Signals

| Signal | State | Notes |
|---|---|---|
| Liveness `GET /health` | *exists* | process is up; no database check, so it must not drive traffic routing |
| Readiness `GET /ready` | *exists* | database reachable within 2 s, read-only, fixed bodies, no detail leaked |
| Access log (`medibridge.access`) | *exists* | method, route template, status, outcome, completion and duration in milliseconds; no query values, identifiers, client address, tokens or bodies |
| Audit events (`audit_logs`) | *exists* | writes only; reads of patient data are not audited (known limitation) |
| Request identifier | proposed | generate per request, return as a response header, include in the access log, so a user report can be matched to a log line; must not be derived from user data |
| Metrics | proposed | request count and latency histogram by route template and status class, database pool in use and waiting, readiness failures, rate-limit refusals; **route templates only**, never raw paths or identifiers, to keep cardinality and privacy bounded |
| Traces | not proposed | little value for one service and one database |

## Logging rules (must hold in production)

No patient data, names, identifiers, tokens, passwords or full request bodies in any log or metric
label. The existing tests cover the access log; they must be extended to any new field. Database error
messages can contain data (`docs/security.md`), so unhandled-error logging needs review before logs
leave the host.

## Alerts (staging first)

| Alert | Condition | Action |
|---|---|---|
| Not ready | readiness fails 3 consecutive minutes | runbook: database unavailable or pool exhausted |
| Error ratio | 5xx above 2% for 5 minutes | runbook: failed release, rollback |
| Latency | p95 above the objective for 10 minutes | runbook: slow queries, pool wait |
| Pool pressure | pool wait time above 1 s for 5 minutes | runbook: pool exhausted |
| Login refusals | rate-limit 429 on login above a threshold for 10 minutes | check for credential guessing, see rate-limiting design |
| Budget | provider budget alert | deployment cost review |

Alerts page a human only for the first two; the rest are tickets, to limit alert fatigue.

## Dashboards

One page: availability, request rate, error ratio, latency percentiles, pool usage, database CPU and
free storage. Dashboards are read-only and restricted to operators.

## Free tooling on the local stack

Now: `docker compose logs -f api`, the sanitized access log, `/health`, `/ready` and `docker stats`. Later, if the
maintainer approves a metrics client library (a new runtime dependency), Prometheus and Grafana run as free open-source
containers on the `backend` network; the alert rules above then become Prometheus rules evaluated locally and
shown on a dashboard, without any paging service. Nothing here needs a paid or hosted service.

Zero-cost probe-based setup (run locally on 2026-12-09): `observability-local.md`. Runbooks for the local stack: `runbooks.md`.

## Needs approval

A metrics library (new runtime dependency), a log and metrics backend, an alert channel, and a
change to the request pipeline for request identifiers. Each is its own pull request with tests first.

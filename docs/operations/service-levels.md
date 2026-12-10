# Service levels and recovery objectives (proposed)

Status: **proposed rehearsal targets for the local Compose deployment (ADR 0005)**, not commitments; the AWS wording
below describes the hypothetical reference only. Load, soak, restore and fault runs exist from one machine on
2026-12-09 (`load-and-fault-testing.md`). Availability over 7 days has **not** been measured. The maintainer must
accept or change the targets.

## Indicators and objectives

| Service level indicator | Definition | Objective (demonstration) | Evidence needed |
|---|---|---|---|
| Availability | Share of 1-minute `GET /ready` probes returning 200 over a rolling 7 days, excluding announced maintenance | 99.0% (about 100 minutes per week) | readiness probe history |
| Read latency | 95th percentile of `GET` requests to patient, provider and appointment lists, measured at the server | under 300 ms at the tested load | load test report |
| Write latency | 95th percentile of `POST/PUT/PATCH` requests | under 500 ms | load test report |
| Login latency | 95th percentile of `POST /auth/login` (password hashing dominates) | under 800 ms | load test report |
| Error ratio | Share of requests answered 5xx, excluding 503 from a failing readiness probe (a 503 caused by database unavailability counts as an error) | under 1% | access logs |
| Freshness of conflicts | Appointment write conflicts return 409, never a silent overwrite | 100% | existing tests, load test with concurrent writers |

A 99% objective is deliberate: single instance, single-AZ database, no standby. A higher figure would
be a claim the architecture cannot support (ADR 0004).

## Recovery objectives

| Objective | Target | Basis | Evidence needed |
|---|---|---|---|
| Recovery point (RPO), local stack | the age of the latest manual `pg_dump` backup | no point-in-time recovery locally; take a backup before each schema-changing release and before demonstrations | backup file timestamps |
| Recovery point (RPO), hypothetical AWS | 15 minutes or better | managed point-in-time recovery; unverified | restore drill |
| Recovery time (RTO), restore from backup, local stack | 15 minutes | measured in containers: 0.6 s dump and 0.7 s restore for a 433 KB synthetic backup, so the figure is dominated by operator steps; says nothing about large databases | `docs/deployment/local-deployment.md` section 7 |
| RTO, bad release | 15 minutes | check out the previous commit and rebuild (schema changes are forward only); about 20 s in the drill with a warm build cache | `runbooks.md` R8 |

## Error budget policy

At 99.0% the budget is about 100 minutes per 7 days. When more than half is used, new feature
deployments pause until the cause is understood. This is a proposal for a team process; a single
maintainer demonstration may relax it, but should say so.

## Out of scope

Multi-region failover, zero-downtime schema changes beyond the expand and contract rule, and any
availability commitment to real users.

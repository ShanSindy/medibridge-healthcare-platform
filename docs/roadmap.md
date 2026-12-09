# Roadmap, revised for a strict zero-cost budget (2026-12-09)

Supersedes the Phase 7 to 9 plan that assumed a cloud account. Rule: no paid resource, trial, subscription, domain or
payment information, and no free-tier or credit allowance that can turn into a charge. The AWS design is kept as a
hypothetical reference only (`docs/deployment/reference-architecture.md`).

Status key: done / written, unverified / not started.

## Phase 7: reproducible local deployment

| # | Item | State |
|---|---|---|
| 7.1 | ADR 0005: zero-cost local deployment | done |
| 7.2 | Compose stack, three images, internal network, same-origin proxy, hardening options | written, not built or run (no container engine here) |
| 7.3 | Least-privilege database roles, verified on PostgreSQL 18 | done, 20/20 checks |
| 7.4 | Secrets from files, generator script | written; generator and entrypoint not exercised in a container |
| 7.5 | Backup and restore procedure, verified with `pg_dump`/`pg_restore` | done, 12/12 checks (host programs, not containers) |
| 7.6 | Free tooling checklist, free hosting evaluation | done (documents; nothing installed or published) |
| 7.7 | First real container run by the maintainer, acceptance criteria in `local-deployment.md` section 9 | needs tooling approval |
| 7.8 | Optional: demo-mode static site on GitHub Pages | not started; needs approval and a repository visibility decision |

## Phase 8: operations and reliability, locally

| # | Item | State |
|---|---|---|
| 8.1 | Readiness and liveness endpoints | done (PR #76) |
| 8.2 | Service levels, observability design, runbook templates | written, proposed; probe-based local observability configuration (`observability-local.md`) and runbooks (`runbooks.md`) written, never run |
| 8.3 | Standard-library load script and local load runs (scenarios L1 to L6) | done for L1, L2, L4, L5, L6 and write and login latency (two local runs; the first found and fixed a `/ready` defect); L3 run for 20 minutes with a valid memory sample (flat), not the planned 2 hours |
| 8.4 | Local fault injection (F1 to F6) | F1, F3, F4 and killed connections run on a private temporary PostgreSQL cluster (not the Compose stack); F2, F5, F6 need container tooling |
| 8.5 | Timed backup/restore drill inside containers | not started |
| 8.6 | Request identifiers and metrics | not started; metrics need an approved dependency |

## Phase 9: portfolio presentation

| # | Item | State |
|---|---|---|
| 9.1 | Demonstration outline and accessibility plan | written, nothing performed |
| 9.2 | Production-readiness assessment table, every row linked to evidence | security self-assessment written (`docs/portfolio/security-assessment.md`, controls linked to evidence, gaps listed); architecture diagrams written, not rendered (`docs/portfolio/architecture-diagrams.md`); full readiness table not started |
| 9.3 | Accessibility checks beyond automated tests (keyboard, screen reader, zoom, browsers) | not started; needs a human |
| 9.4 | README alignment (scope, limits, AI-assisted verification disclosure unchanged) | not started |
| 9.5 | Demo script or recording with synthetic data only | not started |

## Independent hardening continuing alongside

Open decisions recorded in the earlier reports (reason-only edits on completed visits, requiring `version` on
cancel (now implemented), CIDR in `TRUSTED_PROXY_IPS` (now implemented), account lockout, keyset paging) remain with the maintainer.

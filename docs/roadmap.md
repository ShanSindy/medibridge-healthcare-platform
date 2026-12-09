# Roadmap, revised for a strict zero-cost budget (2026-12-09)

Supersedes the Phase 7 to 9 plan that assumed a cloud account. Rule: no paid resource, trial, subscription, domain or
payment information, and no free-tier or credit allowance that can turn into a charge. The AWS design is kept as a
hypothetical reference only (`docs/deployment/reference-architecture.md`).

Status key: done / written, unverified / not started.

## Phase 7: reproducible local deployment

| # | Item | State |
|---|---|---|
| 7.1 | ADR 0005: zero-cost local deployment | done |
| 7.2 | Compose stack, three images, internal network, same-origin proxy, hardening options | written and statically reviewed; not built or run (no container engine here). Web base image moved to `nginx-unprivileged:1.30-alpine` after checking the tag exists |
| 7.3 | Least-privilege database roles, verified on PostgreSQL 18 | done, 20/20 checks |
| 7.4 | Secrets from files, generator script | written; generator and entrypoint not exercised in a container |
| 7.5 | Backup and restore procedure, verified with `pg_dump`/`pg_restore` | done, 12/12 checks (host programs, not containers) |
| 7.6 | Free tooling checklist, free hosting evaluation | done (documents; nothing installed or published) |
| 7.7 | First real container run by the maintainer | procedure written (`docs/deployment/first-run-verification.md`, 17 steps with expected results); needs tooling approval and a run |
| 7.8 | Optional: demo-mode static site on GitHub Pages | not started; needs approval and a repository visibility decision |

## Phase 8: operations and reliability, locally

| # | Item | State |
|---|---|---|
| 8.1 | Readiness and liveness endpoints | done (PR #76) |
| 8.2 | Service levels, observability design, runbook templates, local observability configuration and runbooks | written; never run. Grafana now sits on the internal network behind a loopback-only proxy; image tags verified to exist on 2026-12-09 |
| 8.3 | Standard-library load script and local load runs (scenarios L1 to L6) | done for L1, L2, L4, L5, L6 and write and login latency (two local runs; the first found and fixed a `/ready` defect); L3 run for 20 minutes with a valid memory sample (flat), not the planned 2 hours |
| 8.4 | Local fault injection (F1 to F6) | F1, F3, F4 and killed connections run on a private temporary PostgreSQL cluster (not the Compose stack), before the 503 change; the 503 mapping is test-covered but the fault runs were not repeated. F2, F5, F6 need container tooling |
| 8.5 | Timed backup/restore drill inside containers | procedure written (first-run steps 13 to 16); not run |
| 8.6 | Request identifiers and metrics | not started; metrics need an approved dependency; request identifiers are a small change that has not been requested |

## Phase 9: portfolio presentation

| # | Item | State |
|---|---|---|
| 9.1 | Demonstration outline and accessibility plan | written; the plan's human checks have not been performed. Automated axe checks cover the Patients page and others (no violations) |
| 9.2 | Production-readiness assessment, security self-assessment, architecture diagrams | written (`docs/portfolio/production-readiness.md`, `security-assessment.md`, `architecture-diagrams.md`), every row linked to evidence or marked unverified. Diagram source passed a structure check only (balanced brackets and subgraphs); it was not rendered |
| 9.3 | Accessibility checks beyond automated tests (keyboard, screen reader, zoom, browsers) | not started; needs a human |
| 9.4 | README alignment (scope, limits, AI-assisted verification disclosure unchanged) | done (PR #88) |
| 9.5 | Demo script with synthetic data only | written (`docs/portfolio/demo-script.md`); never rehearsed; no recording |

## Independent hardening continuing alongside

Done: requiring `version` on cancel, CIDR in `TRUSTED_PROXY_IPS`, runtime and test dependency separation, HTTP 503 with
`Retry-After` for temporary database unavailability (connection lost during a commit stays 500 on purpose).
Decided: readiness stays "can serve requests", not "database is up"; the API stays one worker process (the rate limiter is
per process).
Still with the maintainer: reason-only edits on completed visits, account lockout, keyset paging, read auditing.

## Remaining-work checklist (2026-12-09)

Needs the maintainer or a tool that is not installed:

- [ ] Review and run `docs/deployment/windows-docker-setup.md` (WSL 2 and Docker Desktop; needs a restart). Cost $0.
- [ ] Run `docs/deployment/first-run-verification.md` and record the results table; then update `local-deployment.md`
  section 8 and the "not run" notes with the observed facts.
- [ ] After the first successful run: pin the image digests that were tested.
- [ ] Human accessibility checks (keyboard only, screen reader, 200 percent zoom, a second browser) per
  `docs/portfolio/demo-and-accessibility-plan.md`; fix what they find.
- [ ] Render the Mermaid diagrams in a viewer (GitHub's preview is enough) and correct any that fail.
- [ ] Rehearse `docs/portfolio/demo-script.md`.
- [ ] Repository settings: branch protection and required checks (not changeable from the command line session).

Needs a decision before work starts:

- [ ] Application metrics (needs an approved dependency, for example a Prometheus client library).
- [ ] Request identifiers in logs and responses.
- [ ] Account lockout; read auditing; keyset paging; reason-only edits on completed visits.
- [ ] Scaling beyond one worker: needs a shared rate-limit store first.
- [ ] Optional: demo-mode static site on GitHub Pages (needs a visibility decision).

Can be done without anything new, but not yet done:

- [ ] Two-hour soak (20 minutes done; hours-scale leaks are not ruled out).
- [ ] Repeat the fault runs against the 503 behaviour on a private PostgreSQL cluster.
- [ ] F2, F5 and F6 fault scenarios (need containers).

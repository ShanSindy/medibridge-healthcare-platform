# Roadmap, revised for a strict zero-cost budget (2026-12-09)

Supersedes the Phase 7 to 9 plan that assumed a cloud account. Rule: no paid resource, trial, subscription, domain or
payment information, and no free-tier or credit allowance that can turn into a charge. The AWS design is kept as a
hypothetical reference only (`docs/deployment/reference-architecture.md`).

Status key: done / not started / deferred / needs a person.

**Closed on 2026-12-10:** the engineering work of Phases 7 to 9 is complete and application feature development is
frozen. What remains is human verification, demonstration and portfolio preparation.

## Phase 7: reproducible local deployment

| # | Item | State |
|---|---|---|
| 7.1 | ADR 0005: zero-cost local deployment | done |
| 7.2 | Compose stack, three images, internal networks, same-origin proxy, hardening | done; built and verified in containers, defects found and fixed |
| 7.3 | Least-privilege database roles | done, verified on PostgreSQL 18 and inside the stack |
| 7.4 | Secrets from files, generator script | done; rotation drilled |
| 7.5 | Backup and restore | done, including the application running on a restored copy |
| 7.6 | Free tooling checklist, free hosting evaluation | done (documents; nothing published) |
| 7.7 | First real container run and results | done (`docs/deployment/first-run-verification.md`) |
| 7.8 | Pin the tested image digests | done (`docs/deployment/image-updates.md`) |
| 7.9 | Optional: demo-mode static site on GitHub Pages | deferred (2026-12-10) |

## Phase 8: operations and reliability, locally

| # | Item | State |
|---|---|---|
| 8.1 | Readiness and liveness endpoints | done |
| 8.2 | Probe-based monitoring, alert rules, dashboard | done; no notification channel |
| 8.3 | Load runs | done locally, native and in containers |
| 8.4 | Fault injection, F1 to F6 | done on the container stack; a frozen database still gives one 504 |
| 8.5 | 503 for temporary database unavailability | done and observed in containers |
| 8.6 | Two-hour soak | done once locally at a light load |
| 8.7 | Containerized backup and restore | done |
| 8.8 | Runbooks | done; drilled once by their author |
| 8.9 | Request identifiers and application metrics | deferred (2026-12-10) |

## Phase 9: portfolio presentation

| # | Item | State |
|---|---|---|
| 9.1 | Synthetic demonstration environment | done (`scripts/setup_local_demo.py`) |
| 9.2 | Browser verification against the containers | done, scripted |
| 9.3 | Security self-assessment and readiness assessment | done; self-assessment only |
| 9.4 | Automated accessibility and responsive checks | done; screen reader and human checks **need a person** |
| 9.5 | Visual review | done by automation; two defects fixed |
| 9.6 | Architecture diagrams | written; rendering **needs a person** to check on GitHub |
| 9.7 | Demonstration script | done; rehearsal **needs a person** |
| 9.8 | README alignment | done |

## Independent hardening continuing alongside

Done: requiring `version` on cancel, CIDR in `TRUSTED_PROXY_IPS`, runtime and test dependency separation, HTTP 503 with
`Retry-After` for temporary database unavailability (connection lost during a commit stays 500 on purpose).
Decided: readiness stays "can serve requests", not "database is up"; the API stays one worker process (the rate limiter is
per process).
Deferred (2026-12-10): permanent account lockout, expanded auditing of reads and sign-ins, application metrics
dependencies and the GitHub Pages demonstration. A frozen database still giving one 504 is kept as a documented
limitation. Not yet decided: reason-only edits on completed visits and keyset paging.

## Remaining-work checklist

Needs a person:

- [ ] Accessibility checks with a screen reader and by hand (`docs/portfolio/demo-and-accessibility-plan.md`).
- [ ] Open `docs/portfolio/architecture-diagrams.md` on GitHub and confirm each diagram renders.
- [ ] Rehearse `docs/portfolio/demo-script.md`; record it if wanted.
- [ ] Repository settings: decide on branch protection and required checks.

Not planned while feature development is frozen (deferred items are listed above):

- [ ] Alert notification.
- [ ] Request identifiers in logs and responses.
- [ ] Keyset paging; reason-only edits on completed visits.
- [ ] Scaling beyond one worker: needs a shared rate-limit store first.
- [ ] Image vulnerability scanning in CI.

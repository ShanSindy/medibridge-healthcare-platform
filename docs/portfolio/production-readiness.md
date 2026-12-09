# Production-readiness assessment

**Verdict: MediBridge is a portfolio demonstration, not production-ready.** It handles synthetic data only and has
no regulatory, clinical-safety or accessibility-conformance claim. This table says, claim by claim, what has actually
been verified and where the evidence is. Every row without evidence is marked **untested**. Verification so far is
primarily automated and AI-assisted; none of it is independent human verification, and the maintainer retains
ultimate authority.

States: **verified locally** (run on the development machine), **CI** (runs on every pull request), **written** (exists
but never run), **untested**.

| Claim | State | Evidence | Limitation |
|---|---|---|---|
| Backend behaviour matches its tests (about 2,500 tests, coverage gate 85 percent, about 97 percent measured) | CI | CI runs on every pull request | Tests are the authors' own; no mutation testing or external review |
| Every route is permission-checked and contract-pinned | CI | `tests/test_api_contract.py` and per-route tests | Role model is small |
| No lost update on appointments: reschedule and cancel both need the current version | CI, verified locally | PostgreSQL-backed tests; concurrent writers, exactly one winner in 20+ rounds at 8 and 32 clients | One machine, one process |
| Times are serialized as UTC instants and conflicts are handled | CI | tests from the UTC serialization change | Browser display zone not verified across browsers |
| Readiness reflects the database and recovers without restart | verified locally | private PostgreSQL cluster run (`docs/operations/load-and-fault-testing.md`), `tests/test_readiness.py` | Not run in containers; the 503 mapping for outages is test-covered but the fault runs predate it |
| Rate limiting and trusted-proxy handling | CI | `tests/test_rate_limit*.py` including CIDR and spoofing cases | Per process; no account lockout |
| Read latency, write latency, login latency, 50k-row paging, 3-minute soak | verified locally | load runs 1 and 2 in the same document | One machine, same-host generator, superuser role, development mode; not a guarantee |
| Memory and connections under sustained load | verified locally (20 minutes) | `load-and-fault-testing.md`: 90.8 to 93.3 MB, 9 connections constant, no errors | A slow leak over hours is not ruled out |
| Two-hour soak | **untested** | | only 20 minutes were run |
| Least-privilege database roles | verified locally | evidence `real-roles-verification` (20 of 20 checks) | Compose wiring not run |
| Backup and restore | verified locally | evidence `real-restore-verification` (12 of 12) | host `pg_dump`/`pg_restore`, tiny dataset; container form not run |
| Local container deployment (Compose, Dockerfiles, nginx, secrets, health checks) | written | `docs/deployment/local-deployment.md`, `static-review.md` | **Never built or run**; no container tooling yet |
| Network isolation, non-root, read-only filesystem, header output of the served site | **untested** | | needs a container run (acceptance criteria in `local-deployment.md` section 9) |
| Observability | written | `compose.observability.yaml`, `docs/operations/observability-local.md` | Never run; probe-based only; no application metrics |
| Runbooks | written | `docs/operations/runbooks.md` | Never drilled |
| Dependency vulnerability scanning | CI | pip-audit and npm audit on every pull request | Known-vulnerability databases only; no container image scan |
| Security posture | written | `docs/portfolio/security-assessment.md` | Self-assessment; no penetration test or independent review |
| Accessibility | partly CI | automated axe checks in the frontend tests | **No** screen-reader, keyboard-only, zoom or multi-browser verification (plan in `demo-and-accessibility-plan.md`) |
| Regulatory compliance (HIPAA or other) | **untested, not claimed** | | Out of scope |
| Operations at scale, high availability, TLS, monitoring of a real deployment | **untested, not claimed** | | No deployment exists; budget is zero |

## What would change the verdict

Production use would need, at minimum: a real hosted environment (outside the zero-cost scope), TLS, a metrics and
alerting pipeline, a drilled restore, an independent security review, the accessibility checks above, a decision on
account lockout and read auditing, and a clinical-safety and compliance review for real patient data.

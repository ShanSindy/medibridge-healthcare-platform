# Production-readiness assessment

**Verdict: MediBridge is a portfolio demonstration, not production-ready.** It handles synthetic data only and has
no regulatory, clinical-safety or accessibility-conformance claim. This table says, claim by claim, what has actually
been verified and where the evidence is. Every row without evidence is marked **untested**. Verification is primarily
automated and AI-assisted; none of it is independent human verification, and the maintainer retains ultimate
authority.

States: **verified locally** (run on one development machine, 2026-12-09), **CI** (runs on every pull request),
**untested**.

| Claim | State | Evidence | Limitation |
|---|---|---|---|
| Backend behaviour matches its tests (about 2,500 tests, coverage gate 85 percent, about 97 percent measured) | CI | CI runs on every pull request | Tests are the authors' own; no mutation testing or external review |
| Every route is permission-checked and contract-pinned | CI | `tests/test_api_contract.py` and per-route tests | Role model is small |
| No lost update on appointments: reschedule and cancel both need the current version | CI, verified locally | PostgreSQL-backed tests; concurrent writers with exactly one winner; two browser sessions on the same visit | One machine, one process |
| Local container deployment starts and works | verified locally | [first-run-verification.md](../deployment/first-run-verification.md) | Windows 11 with Docker Desktop, `linux/amd64` only |
| Network isolation, loopback-only ports, non-root API and web, read-only filesystems, response headers | verified locally | same | The database container is not read-only and starts as root; the web container can reach outside networks because it publishes the port |
| Least-privilege database roles | verified locally | same, step 7 | |
| Main workflows in a real browser against the containers | verified locally | sign-in, roles, patients, appointments, FHIR, HL7, audit, failure and unknown-outcome states | Scripted; no person has performed them |
| Database outage answers 503 and recovers without restart | CI, verified locally | [load-and-fault-testing.md](../operations/load-and-fault-testing.md) | A **frozen** database gives a 504 after 35 s to a request holding an open connection |
| Rate limiting and trusted-proxy handling | CI, verified locally | `tests/test_rate_limit*.py`; spoofed `X-Forwarded-For` still limited | Per process; no account lockout; all host clients share one bucket |
| Read, write and login latency; paging to 10,000 rows | verified locally | load results in the same document | Same-host generator, limits raised for the run; not a capacity figure |
| Two-hour soak without growth in memory, connections or latency | verified locally (one run) | [load-and-fault-testing.md](../operations/load-and-fault-testing.md) | 3 requests per second, one machine; says nothing about days of uptime |
| Backup and restore in containers, including running the application on the copy | verified locally | [local-deployment.md](../deployment/local-deployment.md) section 7 | Small synthetic database; manual, unencrypted, no schedule, no off-host copy |
| Monitoring: probes, alert rules, dashboard | verified locally | [observability-local.md](../operations/observability-local.md) | Probes, plus HL7 intake counters that no dashboard or alert uses yet; **no notification is sent** |
| Runbooks | verified locally (one drill) | [runbooks.md](../operations/runbooks.md) | Drilled by their author only |
| Dependency vulnerability scanning | CI | pip-audit and npm audit on every pull request | Known-vulnerability databases only; **container images are not scanned** |
| Security posture | self-assessment | [security-assessment.md](security-assessment.md) | No penetration test or independent review |
| Accessibility | partly CI, verified locally by automation | [demo-and-accessibility-plan.md](demo-and-accessibility-plan.md) | **No** screen-reader or human keyboard testing; Chrome and Edge only |
| Regulatory compliance (HIPAA or other) | **untested, not claimed** | | Out of scope |
| TLS, high availability, operation at scale, a hosted deployment | **untested, not claimed** | | None exists; the budget is zero |

## What would change the verdict

Production use would need, at minimum: a real hosted environment (outside the zero-cost scope), TLS, application
metrics and notified alerting, scheduled and off-host backups with point-in-time recovery, image scanning, an
independent security review, human accessibility testing, a decision on account lockout and read and sign-in
auditing, and a clinical-safety and compliance review before any real patient data.

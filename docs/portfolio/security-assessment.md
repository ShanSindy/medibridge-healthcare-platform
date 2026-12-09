# Security self-assessment

**What this is:** an engineering self-assessment written from the repository and the recorded test and
verification evidence. It is **not** a penetration test, an independent audit, a HIPAA or other regulatory
assessment, or proof of security. The project is a portfolio simulation for synthetic data only
(docs/security.md, "Safety boundary"). Verification so far is primarily automated and AI-assisted; there has
been no independent human security review.

## Controls and the evidence behind each

| Area | Control | Evidence | Gaps |
|---|---|---|---|
| Authentication | Argon2 password hashes, short-lived HS256 JWTs, credentials-version invalidation | Backend tests; docs/security.md | No refresh tokens or revocation list; no password-strength policy |
| Authorization | Role and permission checks on every route | Contract test that probes every route; per-route tests | Role model is simple |
| Input handling | Pydantic validation, parameterised SQL, request body limits | Tests; docs/security.md | No fuzzing was run |
| Concurrency integrity | Optimistic versions on appointment reschedule **and cancel**; exactly one of concurrent writers wins | PostgreSQL-backed tests; local concurrent-writer runs recorded in docs/operations/load-and-fault-testing.md | One machine, one process |
| Abuse resistance | In-process rate limits per client address; trusted-proxy handling (exact IPs and bounded CIDR ranges) | tests/test_rate_limit*.py; docs/rate-limiting-design.md | No account lockout; limits are per process |
| Data protection | Fixed error bodies, no personal data in logs, audit trail in the same transaction | Tests; docs/security.md | Reads and failed writes are not audited; no retention policy |
| Browser | Security headers, same-origin routing, no CORS needed behind the proxy | nginx configuration (static review only) | Headers have not been checked against a running container |
| Secrets | File-based secrets in the Compose stack, generated locally, git-ignored | scripts/make_local_secrets.py; static review | Not run in containers |
| Database | Separate migrator and app roles (verified against a real PostgreSQL) | evidence phase7-local | Compose wiring not run |
| Supply chain | Pinned dependencies, pip-audit and npm audit in CI, runtime and test dependencies separated | CI; requirements files | No image scan (no container tooling) |
| Process | CI on every pull request; guarded, evidence-recorded merges | OPS evidence records | Branch protection is not configured |

## Not assessed

Penetration testing, dependency licensing, container image contents, TLS configuration (none locally), denial
of service beyond the bounded local load runs, physical and organisational controls, and anything about a
real deployment. Any claim of production readiness or regulatory compliance would need work that has not been
done.

## Suggested next steps (no cost)

1. Run the Compose stack for real and confirm the items in docs/deployment/static-review.md.
2. Run an OWASP ZAP baseline scan against the local stack (open source, runs in a container) and record the output unedited.
3. Decide on account lockout and on auditing reads (both are open decisions in docs/security.md).

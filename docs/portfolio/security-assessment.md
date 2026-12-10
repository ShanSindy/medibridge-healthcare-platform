# Security self-assessment

**What this is:** an engineering self-assessment written from the repository and the recorded test and
verification evidence. It is **not** a penetration test, an independent audit, a HIPAA or other regulatory
assessment, or proof of security. The project is a portfolio simulation for synthetic data only
(docs/security.md, "Safety boundary"). Verification so far is primarily automated and AI-assisted; there has
been no independent human security review.

## Controls and the evidence behind each

"Containers" means checked on the running local stack on 2026-12-09 by scripted, non-destructive requests.

| Area | Control | Evidence | Gaps |
|---|---|---|---|
| Authentication | Argon2 password hashes, short-lived HS256 JWTs, credentials-version invalidation | Backend tests. Containers: identical answer for wrong password and unknown user; tampered token refused; deactivation and password rotation end existing sessions; the browser session ends when the token expires | No refresh tokens or revocation list; no password-strength policy; **sign-ins are not audited** |
| Authorization | Role and permission checks on every route | Contract test that probes every route; per-route tests. Containers: anonymous 401, wrong role 403, and the interface neither offers nor requests refused pages | Role model is simple |
| Input handling | Pydantic validation, parameterised SQL, request body limits | Tests. Containers: validation errors do not echo input; quote characters in a search are treated as text; 2 MB body refused with 413 | No fuzzing was run |
| Concurrency integrity | Optimistic versions on appointment reschedule **and cancel**; exactly one of concurrent writers wins | PostgreSQL-backed tests; concurrent runs and two browser sessions on the containers | One machine, one process |
| Abuse resistance | In-process rate limits per client address; trusted-proxy handling | Tests. Containers: 429 after ten sign-in attempts despite a different forged `X-Forwarded-For` on each | No account lockout; limits are per process; all host clients share one bucket |
| Data protection | Fixed error bodies, no personal data in logs, audit trail in the same transaction | Tests. Containers: API logs from the fault runs held no secret values or SQL | Reads and failed writes are not audited; no retention policy; data at rest and backups are not encrypted |
| Browser | Content-Security-Policy and related headers, same-origin routing, token in memory only | Containers: headers present, no CSP violations in the browser runs, nothing sensitive in web storage or cookies, no CORS grant to a foreign origin | No `Strict-Transport-Security` because there is no TLS |
| Network and containers | Only `127.0.0.1` ports published; API and web non-root, read-only, no capabilities | Containers: LAN address refused; API and database have no outbound network | The database container starts as root and is writable; the web container has outbound network |
| Secrets | File-based secrets, generated locally, git-ignored, never in images or process arguments | Containers: mounted read-only; image listing holds no local files; rotation drilled | Plain files on the host disk, protected by the account's file permissions |
| Database | Separate migrator and application roles | Containers: the application role was refused five schema statements; password required over TCP | Superuser over the local socket inside the container |
| Supply chain | Pinned dependencies and image digests; pip-audit and npm audit in CI | CI; `tests/test_deploy_image_pins.py` | **Container images are not scanned**; pins are updated by hand |
| Process | CI on every pull request; guarded, evidence-recorded merges | OPS evidence records | Branch protection is not configured |

## Observations

- The interactive API documentation (`/api/docs`) and the OpenAPI description are served without sign-in. They
  describe routes, not data. A hosted deployment should decide whether to disable them.
- nginx's access log records the `X-Forwarded-For` string a client sent, although the API receives the real address.
  Do not treat that log field as an identity.

## Not assessed

Penetration testing, dependency licensing, vulnerabilities inside the container images, TLS configuration (none
locally), denial of service beyond the bounded local load runs, physical and organisational controls, and anything
about a real deployment. Any claim of production readiness or regulatory compliance would need work that has not been
done.

## Suggested next steps (no cost)

1. Scan the pinned images with a free scanner and record the output unedited.
2. Run an OWASP ZAP baseline scan against the local stack and record the output unedited.
3. Revisit permanent account lockout and the auditing of reads and sign-ins, both deferred on 2026-12-10.
4. Consider protecting `main` so that the CI checks are required.

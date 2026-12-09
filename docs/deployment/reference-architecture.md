# Hypothetical AWS reference architecture (design only, not planned)

> **Superseded as a plan by ADR 0005.** The project has a strict $0 budget; the real deployment target is the local
> Compose stack in `local-deployment.md`. This document is kept as an architecture exercise: it shows how the same
> application would be placed on a managed cloud. No part of it will be provisioned, and its acceptance criteria are
> not obligations.

Companion to ADR 0004. **Nothing in this document has been provisioned or run in a cloud account.**
Section 12 separates what was verified locally from what is untested.

## 1. Diagram

```mermaid
flowchart LR
  user([Browser]) -- HTTPS --> cf[CloudFront<br/>TLS, response headers policy]
  cf -- "/ (static)" --> s3[(S3 bucket<br/>private, origin access control)]
  cf -- "/api/* (HTTPS, secret origin header)" --> alb[ALB<br/>HTTPS listener]
  alb -- HTTP, SG-restricted --> api[ECS Fargate task<br/>uvicorn + FastAPI]
  api -- "TLS, app role" --> rds[(RDS PostgreSQL<br/>private subnet)]
  mig[One-off migration task<br/>alembic, migration role] -- TLS --> rds
  api -. logs .-> cw[CloudWatch Logs]
  api -. read at start .-> sm[Secrets Manager]
  gh[GitHub Actions<br/>OIDC, short-lived role] -- push image --> ecr[ECR]
  gh -- sync static build --> s3
  gh -- run task / update service --> ecs[ECS control plane]
```

## 2. Trust boundaries

| Boundary | Crosses | Controls |
|---|---|---|
| Internet to CloudFront | Untrusted browsers | TLS 1.2+, response headers policy, edge rate rule on `/api/auth/login` (recommended, untested) |
| CloudFront to ALB | Edge to VPC | HTTPS; ALB accepts only requests carrying a secret header value set by CloudFront (so the ALB is not a second public front door); ALB security group |
| ALB to task | Inside VPC | Task security group allows the ALB's group only; port 8000 |
| Task to database | Inside VPC | TLS required by the database parameter group; database security group allows only the task and migration task groups; no public endpoint |
| CI to cloud | Pipeline | GitHub OIDC trust limited to this repository and branch; roles scoped per action (push image, sync bucket, run migration); no long-lived keys |
| Operator to cloud | Humans | Console and CLI access by named identities with MFA; no shared accounts |

The application trusts `X-Forwarded-For` only from the addresses in `TRUSTED_PROXY_IPS`. The ALB's
addresses are not fixed, so this needs either an approved change to accept the VPC subnet range
(see `docs/rate-limiting-design.md`) or relying on the edge rule. Until decided, per-client limiting
at the application sees the ALB as the client.

## 3. Same-origin routing

CloudFront has two behaviours on one domain: default `/*` to the S3 origin (single-page fallback:
403/404 returns `index.html` with status 200 for client routes) and `/api/*` to the ALB origin with a
cache policy that disables caching and forwards `Authorization`. The path prefix `/api` is removed
before the request reaches FastAPI (CloudFront Function or the ALB rule), matching the Vite proxy used in
development (`rewrite: /api -> ""`). The frontend is built with `VITE_DATA_SOURCE=api` and
`VITE_API_BASE_URL=/api`, so no cross-origin request exists and `CORS_ALLOWED_ORIGINS` stays unset
(production then allows none).

## 4. Security headers

The API already sets its own fixed headers (`http_policy.py`). The static site needs a CloudFront
response headers policy. Proposed values (modelled on `frontend/preview-csp.ts`, checked in the
preview server only):

- `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`
- `Strict-Transport-Security: max-age=31536000` (add `includeSubDomains` only if every subdomain is HTTPS)
- `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`
- `Permissions-Policy` denying features the application does not use.

Acceptance: a header scan of the deployed site shows these on `/` and on a static asset; HSTS is
absent on plain HTTP; `/api/*` responses keep the API's own headers.

## 5. Secrets and configuration

| Setting | Source | Note |
|---|---|---|
| `JWT_SECRET_KEY` | Secrets Manager | at least 48 random characters; rotation invalidates sessions |
| `DB_PASSWORD` (app role) | Secrets Manager | separate secret from the migration role's |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` | task definition environment | not secret |
| `MEDIBRIDGE_ENV=production` | task definition | enables the production start-up checks |
| `TRUSTED_PROXY_IPS`, `RATE_LIMIT_*` | task definition | see the rate-limiting design |
| `DB_POOL_*`, `DB_*_TIMEOUT_SECONDS` | task definition | defaults are acceptable for one task |

No secret is stored in the repository, an image layer or Terraform state values that are not
marked sensitive. Secret values are injected by the container platform at start; the process never logs them.

## 6. Database roles

| Role | Rights | Used by |
|---|---|---|
| `medibridge_migrator` | owns the schema; DDL | the one-off migration task only |
| `medibridge_app` | `SELECT, INSERT, UPDATE, DELETE` on application tables, `USAGE` on sequences; no DDL, not owner | the API |

The application and `alembic` currently expect to run as the object owner in development. Splitting the
roles needs default privileges (`ALTER DEFAULT PRIVILEGES ... GRANT ... TO medibridge_app`) and a
test that the application works with the restricted role. **That test has not been written or run**;
it is acceptance criterion A6 below.

## 7. Container build (local files, not built here)

`deploy/api.Dockerfile` has two targets: `api` (runtime dependencies only) and `migrations` (adds
Alembic, runs `alembic upgrade head`). Properties: a non-root user, no secrets or `.env` in the image
(`.dockerignore` excludes them), and configuration only from environment variables at start. The base
image tag is not pinned to a digest; pin one before release. The frontend is a static build
(`npm ci && npm run build` with the variables in section 3) uploaded to S3 and needs no image.
The development machine has no container runtime, so **the Dockerfile has not been built or run**.
CI building it is acceptance criterion A1. The `.dockerignore` excludes `tests`, so the image cannot run
the test suite.

Observation for review: `requirements.txt` includes `pytest` and `httpx`. They are test tools and
would ship in the image. Moving them to `requirements-dev.txt` is a separate change that needs approval.

## 8. Deploy and rollback

1. CI builds the API image from the merged commit, tags it with the commit SHA, scans it, pushes it to ECR.
2. CI builds the frontend with `VITE_DATA_SOURCE=api VITE_API_BASE_URL=/api`.
3. The migration task runs `alembic upgrade head` with the migrator role, from the same image tag. A
   failure stops the deploy before any traffic changes.
4. The service is updated to the new image; the ALB health check uses `GET /ready`.
   The deployment circuit breaker rolls back automatically when new tasks fail readiness.
5. The static build is synced to S3 and the CloudFront cache is invalidated for `index.html` only
   (assets carry content hashes).

Rollback: redeploy the previous image tag (and the previous static build from its commit). Schema
changes have **no automatic downgrade** (the appointment migration has none); therefore every
migration must be backward compatible with the previous release for one deploy, and a destructive
change is split into expand, deploy, then contract steps across releases.

Migration ordering rule: migrate first, deploy second, with additive-only changes in the migrating release.

## 9. Backup and recovery

RDS automated backups with point-in-time recovery (retention 7 days for a demonstration), encryption at
rest, and a manual snapshot before each schema-changing release. Recovery objectives are in
`docs/operations/service-levels.md`. A restore is only proven by performing one (acceptance
criterion A9); until then the objective is unverified.

## 10. Budget safeguards and abuse prevention

- First resource: an AWS Budget with notifications at 50%, 80% and 100% of the approved ceiling, to
  two recipients, plus a cost anomaly alert.
- A tag on every resource (`project`, `environment`, `expires`) and a teardown procedure; the
  demonstration environment is destroyed after use.
- Fargate task count fixed at one with auto scaling disabled; no unbounded queues.
- Log retention set (for example 14 days) so log volume cannot grow without bound.
- The demonstration holds synthetic data only, with no registration endpoint and accounts created by
  an operator (`provision_user.py`). Login rate limits stay at 10 per minute per client, with the edge
  rule as the authoritative control. Request body and header size limits already exist
  (`request_limits.py`). The demonstration address is not published beyond people who need it.

## 11. Acceptance criteria

| # | Criterion | Evidence required |
|---|---|---|
| A1 | Both images build in CI from a clean checkout and run as non-root | CI log, `docker inspect` user |
| A2 | The API container starts with production settings and `GET /ready` returns 200 against a real database, 503 when it is unreachable | run log |
| A3 | A header scan of the deployed site matches section 4 | scan output |
| A4 | A request to `/api/health` through CloudFront returns 200 and no CORS configuration is set | curl output |
| A5 | Direct access to the ALB and to the database from the internet fails | connection attempts recorded |
| A6 | The API works end to end with the restricted `medibridge_app` role and cannot run DDL | test run, failed DDL attempt |
| A7 | A deploy with a deliberately failing migration changes no traffic | pipeline run |
| A8 | Rollback to the previous image tag restores service | pipeline run |
| A9 | A restore from backup to a new instance yields a working database, with elapsed time recorded | restore log |
| A10 | The Budget alert fires on a test threshold | notification received |
| A11 | `terraform plan` (or equivalent) is reviewed before any apply and the environment can be created and destroyed from code | plan output, teardown log |

## 12. Verified locally and untested

| Item | State |
|---|---|
| `GET /ready` and `GET /health` behaviour, 503 on database failure | **Locally verified** (tests and a real-backend run against a disposable database) |
| Production start-up validation (`MEDIBRIDGE_ENV=production` checks) | **Locally verified** by the existing test suite |
| Frontend API-mode build with same-origin `/api`, contains no demo dataset | **Locally verified** by the existing build-separation test |
| Rate limiting behind a trusted proxy, single versus multiple instances | **Locally verified** (unit tests of `rate_limit.py`) |
| Container images | **Untested**: written, not built; no container runtime on the development machine |
| Restricted application database role | **Untested** |
| CloudFront, ALB, ECS, RDS, Secrets Manager, OIDC, WAF, CloudWatch, Budgets | **Untested**: no cloud account has been used |
| Terraform source | **Not written**: Terraform/OpenTofu is not installed and unvalidated infrastructure code would be unreviewable; to follow once the tool and a staging account are approved |
| Costs | **Estimates**, unchecked against current provider prices |

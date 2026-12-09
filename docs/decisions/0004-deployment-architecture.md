# ADR 0004: Deployment architecture for a time-boxed, synthetic-data demonstration

Status: **superseded by ADR 0005 (zero-cost local deployment)**, kept as a **hypothetical AWS reference architecture**. It is not a plan, and nothing here may be provisioned under the $0 budget. Original status: proposed. Nothing described here has been provisioned, deployed, priced by a provider or
tested in a cloud account. It needs the maintainer's decision before any implementation. Date: 2026-12-09.

## Context

MediBridge is a React single-page frontend, a FastAPI backend (uvicorn, per-process rate limiter),
PostgreSQL 18 and Alembic migrations. The repository holds **synthetic data only**. The goal of
Phase 7 is a reproducible, least-privilege deployment that a reviewer can read, with a bounded cost.
It is not a claim that the application is ready for real patient data; see
`docs/security.md` for the known limitations that stand regardless of where it runs.

Constraints that shape the choice:

- The rate limiter is in-process (`docs/rate-limiting-design.md`): exact for one instance.
- Readiness (`GET /ready`) checks the database within 2 seconds; liveness (`GET /health`) does not.
- Production mode refuses localhost CORS and requires a strong signing key and a database password.
- The frontend sends bearer tokens and is built to call the API on its own origin (`/api`), so
  same-origin routing avoids CORS entirely.
- No new runtime dependency, paid service or cloud account is authorised yet.

## Options

| | A. AWS container reference | B. Single small VM | C. Managed PaaS |
|---|---|---|---|
| Frontend | S3 + CloudFront | Reverse proxy on the VM | Static host of the PaaS |
| API | ECS Fargate, 1 task, behind an ALB | Container on the VM | PaaS web service |
| Database | RDS PostgreSQL, single-AZ, private subnet | PostgreSQL on the VM, or a small managed one | PaaS managed PostgreSQL |
| Secrets | Secrets Manager | Files with owner-only access, or SSM Parameter Store | PaaS secrets |
| CI to cloud | GitHub OIDC role, no stored keys | SSH key or OIDC to a registry | PaaS Git integration |
| Logs/metrics | CloudWatch | Journald and a small agent | PaaS logs |
| IaC | Terraform (needs install and state) | Optional | Mostly console |
| Operations effort | Medium (many parts, all managed) | Low to start, higher to keep safe (patching, backups) | Lowest |
| Fidelity to a real production shape | High | Low | Medium |
| Portability / lock-in | AWS | Low | PaaS |

### Cost (labelled estimates, monthly, one small always-on environment, USD)

These are order-of-magnitude figures from general knowledge of public list prices. They are **not**
quotes, were not checked against a provider's current price list in this session, and vary by region.
Verify with the provider's calculator before any decision.

| Item | A | B | C |
|---|---|---|---|
| Compute (API) | 8 to 15 (0.25 vCPU / 0.5 GB Fargate) | 6 to 15 (one small instance, also hosts DB and proxy) | 5 to 15 |
| Load balancer | 16 to 25 | 0 (proxy on the VM) | included |
| Database | 12 to 20 (smallest instance + 20 GB) | 0 (on the VM) or 15 to 25 | 7 to 20 |
| Frontend + CDN | 1 to 3 | 0 | 0 |
| NAT gateway (if tasks sit in private subnets) | 30 to 40 | 0 | 0 |
| Secrets, logs, registry, backups | 3 to 10 | 1 to 5 | 0 to 5 |
| **Indicative total** | **about 40 to 75 without a NAT gateway; 70 to 115 with one** | **about 10 to 45** | **about 15 to 40** |

The NAT gateway is the largest avoidable item in A; see the design below for how to avoid it.

## Decision (recommended, pending approval)

Adopt **Option A, reduced**, as the documented reference design, deployed **only when a reviewer or
demonstration needs it and torn down afterwards**:

- one Fargate task (so the in-process limiter is exact), one ALB, one RDS instance, single-AZ;
- no NAT gateway: tasks run in subnets with VPC endpoints for ECR, Secrets Manager and CloudWatch
  Logs plus an S3 gateway endpoint, or, as a cheaper but weaker alternative, in public subnets with
  a security group that allows inbound only from the ALB;
- the database has no public endpoint and accepts connections only from the task's security group;
- CloudFront serves the static frontend and routes `/api/*` to the ALB, so the browser sees one origin;
- an AWS Budget with alerts at fixed thresholds is the first resource created.

**Fallback.** If the maintainer judges A too costly or too heavy for a demonstration, use Option B
(one VM with a reverse proxy and containers), accepting weaker backup, patching and isolation, and
keep the same container images, headers and routing rules, which are provider-neutral.

Reasons: A exercises the practices a reviewer expects (private database, secrets manager, short-lived
CI credentials, immutable images, infrastructure as code) at a cost that a time-boxed deployment keeps
to tens of dollars; B and C are cheaper but demonstrate less. Single-instance operation removes the
need for a shared rate-limit store.

## Consequences

- Stateless API container, all configuration from environment variables and secrets.
- Migrations run as a separate one-off task with a different database role from the API
  (see `docs/deployment/reference-architecture.md`).
- Rolling deploys of a schema change must be backward compatible with the old code for the overlap
  (the appointment `version` migration documents the one known exception).
- Everything below the container line (cloud resources, Terraform, OIDC, WAF) is **untested** until
  the maintainer approves a staging account.

## Approvals needed

Cloud account and region; monthly budget ceiling; whether to install Terraform or OpenTofu (not
installed on the development machine); the single-instance constraint; the data-protection posture
for anything beyond synthetic data.

# MediBridge

[![MediBridge CI](https://github.com/ShanSindy/medibridge-healthcare-platform/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ShanSindy/medibridge-healthcare-platform/actions/workflows/ci.yml?query=branch%3Amain)

MediBridge is a healthcare interoperability and clinical-operations simulation. A FastAPI
and PostgreSQL backend receives HL7 v2 ADT registration messages, manages patients,
providers and appointments, and exposes selected data as HL7 FHIR R4 resources. A React
dashboard presents the data.

> **Synthetic data only.** MediBridge is a portfolio and educational healthcare simulation
> intended exclusively for synthetic data. It has not been certified for clinical use or
> assessed for HIPAA compliance. Do not enter real patient information or deploy it for
> clinical operations.

## The problem it models

Hospital systems exchange patient information in more than one way. Registration and
admission systems typically publish **HL7 v2** event messages ("a patient was registered",
"a patient's details changed"), while newer applications read data through **FHIR**
resource APIs. MediBridge models a small integration service between the two: it accepts
ADT messages, keeps its own patient, provider and scheduling records, and serves those
records over REST and FHIR, with authentication and role-based access control.

MediBridge has not been tested with live hospital or EHR systems, and it does not claim
HL7 v2 or FHIR conformance.

## Current capabilities

**Backend (implemented)**

| Area | What exists |
|---|---|
| Patients | REST create, read, update, delete and list |
| Providers | REST create, read, update, delete and list |
| Appointments | Create, read, list, update and cancel; overlapping scheduled appointments for a provider are rejected by a database constraint |
| Security | JWT bearer authentication, Argon2id password hashing, four roles mapped to permissions |
| Audit | Successful writes to patients (REST and HL7), providers, appointments and operator user-lifecycle changes write an audit event in the same transaction. Reads, sign-ins and failed attempts are not audited, except a reused HL7 control ID with different content ([details](docs/security.md#known-limitations)) |
| HL7 v2 | `ADT^A04` registration and `ADT^A08` update over HTTP from configured senders, source-scoped patient identifiers with audited reconciliation, message tracking, duplicate detection, optional HL7 ACK responses |
| FHIR R4 | CapabilityStatement, plus read and search for Patient, Practitioner and PractitionerRole |

**Frontend dashboard**

The dashboard runs on bundled synthetic data by default ("demo mode"). In API mode,
only some screens read from the backend:

| Screen | Status |
|---|---|
| Sign-in | Connected to the backend (`/auth/login`, `/auth/me`) |
| Dashboard | Live for admin and clinician: summary counts and daily trends from `/dashboard/summary` and `/dashboard/trends`, plus API health |
| Patients | Live: server-side search and paging, a profile panel, and registration and editing for admin and clinician (read-only for scheduler) |
| Providers | Live read-only list and detail |
| Appointments | Live in API mode: server-filtered schedule, booking, rescheduling and cancelling for admin and scheduler (clinicians read only); synthetic in demo mode |
| FHIR Explorer | Live in API mode: read-only search of Patient, Practitioner and PractitionerRole and the capability statement; static examples in demo mode |
| HL7 Integration | Live in API mode for administrators: message-processing metadata; a static sample in demo mode |
| Audit Logs | Live in API mode for administrators: audit events with server-side filters and paging; empty in demo mode |
| Settings | Simulated latency and failures for demo mode, stored in the browser |

See the [frontend README](frontend/README.md) for the exact behaviour of each mode.

## Architecture

```mermaid
flowchart LR
    subgraph browser["Browser"]
        demo["React dashboard, demo mode<br/>bundled synthetic data, no API calls"]
        apimode["React dashboard, API mode"]
    end
    proxy["Vite dev / preview server<br/>/api proxy, local development only"]
    clients["API clients<br/>Swagger UI, curl"]
    sender["Simulated HL7 v2 sender"]

    subgraph app["FastAPI application, main.py"]
        routers["8 router modules in routers/<br/>system, auth, audit_logs, patients,<br/>providers, appointments, hl7, fhir"]
        deps["auth_dependencies.py + permissions.py<br/>protected routes only"]
    end

    services["Service modules<br/>provider, appointment, hl7, audit, user, auth"]
    inline["Inline SQL<br/>patient routes, FHIR Patient routes"]
    db[("PostgreSQL<br/>schema from migrations/000 to 007")]

    apimode --> proxy --> routers
    clients --> routers
    sender -- "POST /hl7/adt" --> routers
    routers --> deps
    deps -- "user lookup" --> services
    routers --> services
    routers --> inline
    services --> db
    inline --> db
```

Four routes are public (`/`, `/health`, `/fhir/metadata`, `/auth/login`); every other
operation requires a bearer token and, except `/auth/me`, a specific role or permission.
Persistence does not all go through one layer: patient and FHIR Patient handlers run
their own SQL, while providers, appointments, HL7, users and audit logs use service
modules. There is no production deployment architecture yet; the proxy above exists
only in Vite's development and preview servers.

More detail, including request, HL7 and FHIR flow diagrams, is in
[docs/architecture.md](docs/architecture.md).

## Technology

| Layer | Technology |
|---|---|
| Backend | Python 3.14, FastAPI, Pydantic, Uvicorn |
| Database | PostgreSQL (CI uses 18), psycopg 3, SQLAlchemy 2.1 Core (shared connection pool, adopted one service at a time), plain SQL migrations applied by `migrate.py` |
| Security | PyJWT (HS256), argon2-cffi |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS (Node.js 26) |
| Quality | pytest, coverage.py, Ruff, ESLint, Vitest, pip-audit, npm audit, GitHub Actions |

Exact versions are pinned in [requirements.txt](requirements.txt),
[requirements-dev.txt](requirements-dev.txt) and
[frontend/package-lock.json](frontend/package-lock.json).

## Getting started

You need Python 3.14, PostgreSQL, Node.js 26 and Git. In short:

1. Create a virtual environment and install `requirements-dev.txt`.
2. Create a PostgreSQL database owned by a dedicated, non-superuser role.
3. Copy [.env.example](.env.example) to `.env` and fill it in.
4. Run `python migrate.py`, create a first user, and start `uvicorn main:app`.
5. In `frontend/`, run `npm ci` and `npm run dev`.

Alternatively, a zero-cost Docker Compose setup runs the whole stack on one machine, bound to
`127.0.0.1`, with a synthetic demonstration database:

```
python scripts/make_local_secrets.py
python scripts/setup_local_demo.py
```

Then open `http://127.0.0.1:8080`. It was verified on Windows 11 with Docker Desktop and is for local
demonstration only (no TLS). See [docs/deployment/local-deployment.md](docs/deployment/local-deployment.md),
the [verification results](docs/deployment/first-run-verification.md) and the
[demonstration script](docs/portfolio/demo-script.md).

The full procedure for Windows PowerShell and POSIX shells, including creating the
first user with `provision_user.py` and troubleshooting, is in
[docs/getting-started.md](docs/getting-started.md). It was followed end to end on Windows;
the guide states which steps were executed and how. The frontend runs on its own in demo
mode with no backend.

## API

With the backend running, interactive documentation is served at
`http://localhost:8000/docs` (Swagger UI) and `http://localhost:8000/redoc`.
[docs/api.md](docs/api.md) lists every operation with its access rule and walks through
authentication, patients, providers, appointments, errors, HL7 and FHIR with synthetic
examples.

## Healthcare interoperability

- HL7 v2 `ADT^A04` and `ADT^A08` messages are accepted as `text/plain` over HTTP (no MLLP).
- Responses are JSON, or an HL7 ACK (`AA`, `AR`, `AE`) when the client asks for
  `application/hl7-v2`.
- Repeated messages are detected by sending application, facility and control ID.
- FHIR R4 (4.0.1) Patient, Practitioner and PractitionerRole support read and search with
  `_count` and `_offset` paging. JSON only; no create or update.

Scope, field mappings and limitations: [docs/interoperability.md](docs/interoperability.md).

## Frontend

![MediBridge dashboard in demo mode, showing summary cards for patients, providers, appointments and HL7 messages, an appointment activity chart and a patient demographics panel](docs/images/dashboard-demo.png)

*Dashboard in demo mode. All figures come from synthetic records bundled with the
frontend; no backend is involved.*

![MediBridge dashboard in API mode, signed in as a clinician, showing the total of six patients and their gender breakdown, a notice that other sections are unavailable in API mode, and the system status panel](docs/images/dashboard-api.png)

*Dashboard in API mode. The patient total and demographics come from `GET /patients` on a
local backend with a database of synthetic records. Sections the API cannot supply are
hidden, and the database status is shown as "Not reported" because `/health` does not
check it.*

![MediBridge patient registry in API mode, listing six synthetic patients with name, ID, date of birth, age and gender, and a notice that contact and care fields are not returned by the backend](docs/images/patients-api.png)

*Patient registry in API mode, showing the synthetic records stored in a local database.
The backend returns only the patient ID, name, date of birth and gender, so the demo-only
columns are hidden.*

![MediBridge provider directory in API mode, listing three synthetic providers with specialty, phone and email, and a notice that credentials, department, location and availability are not stored by the backend](docs/images/providers-api.png)

*Provider directory in API mode, read from `GET /providers` (synthetic records in a local
database). The Appointments, FHIR Explorer, HL7 Integration and Audit Logs pages also read from
the API in API mode.*

The interface is built on shared design tokens and components with a responsive
application shell (drawer, icon rail, full sidebar). Tokens, contrast ratios, navigation
behaviour, components and how accessibility was checked, including what was not checked:
[docs/design-system.md](docs/design-system.md).

## Engineering quality

- **CI** runs three jobs on pull requests and pushes to `main`: backend (Ruff lint and
  format, pytest against PostgreSQL 18 as a non-superuser role, coverage), frontend
  (ESLint, TypeScript, Vitest, production build) and dependency audits (pip-audit,
  npm audit).
- **Coverage threshold:** CI fails if combined line and branch coverage of the measured
  application and safety code drops below **85%**.
- **Latest local measurement** (revision `b995c38`, 2026-11-21): 731 backend tests passed
  and 2 were skipped intentionally; combined coverage 90.97%; 176 frontend tests passed.
  These figures are a snapshot, not continuously updated. CI reports pass or fail per job.
- **Test isolation:** every backend test run creates its own disposable PostgreSQL
  database, empties it around each test and drops it when the run finishes normally; a
  run that is interrupted can leave it behind, and later runs report such leftovers.
  Misconfigured or unsafe runs are refused.
- **Regression tests** pin the API contract (all 29 operations, their access rules and
  routing) and the router architecture.

Commands and details: [docs/development-and-testing.md](docs/development-and-testing.md).
Passing tests and clean dependency audits do not mean the application is secure.

## Security

JWT authentication, Argon2id password hashing, role-based permissions, parameterised SQL
and database constraints are in place. Known gaps are documented openly, among them:
reads, sign-ins and failed attempts are not audited, login is rate limited per client
address but there is no account lockout, and branch protection is not configured. See
[docs/security.md](docs/security.md), the [security self-assessment](docs/portfolio/security-assessment.md)
and the claim-by-claim [production-readiness assessment](docs/portfolio/production-readiness.md)
(verdict: a portfolio demonstration, not production-ready).

## Development methodology

MediBridge is developed through an AI-assisted engineering workflow. ChatGPT supports
architectural planning and technical review, while Claude Code assists with
implementation, test design, documentation, and verification. Work is organized into
scoped pull requests with automated quality and security checks. The repository
maintainer retains ultimate authority and has delegated routine engineering, review and merge decisions to Claude Code within defined limits; merges follow only after the required automated checks pass on the exact commit. Verification evidence is generated primarily through
automated tests and AI-assisted execution and review; it is not represented as
independent human verification.

## Roadmap

The roadmap is a proposal and may change. There are no committed dates.

**Phase 1: Engineering foundation** (complete; status as of 2026-11-22)

| Task | Status |
|---|---|
| 1. Database integrity error handling | Done ([#17](https://github.com/ShanSindy/medibridge-healthcare-platform/pull/17)) |
| 2. Disposable test-database isolation | Done ([#18](https://github.com/ShanSindy/medibridge-healthcare-platform/pull/18)) |
| 3. Quality gates and CI | Done ([#19](https://github.com/ShanSindy/medibridge-healthcare-platform/pull/19)) |
| 4. API router refactoring | Done ([#20](https://github.com/ShanSindy/medibridge-healthcare-platform/pull/20)) |
| 5. Documentation | Done ([#21](https://github.com/ShanSindy/medibridge-healthcare-platform/pull/21)) |
| 6. PostgreSQL integration testing | Done ([#22](https://github.com/ShanSindy/medibridge-healthcare-platform/pull/22)) |

First users are created with `provision_user.py`, and an authorized demonstration
database can be loaded with reproducible synthetic records using `seed_demo_data.py`
(see [docs/getting-started.md](docs/getting-started.md), steps 6 and 7), or with a much larger
fictional dataset using `seed_synthetic_dataset.py` ([docs/synthetic-data.md](docs/synthetic-data.md)).

**Later phases (proposed)**

| Phase | Focus, including known backlog items |
|---|---|
| 2. Database modernization | SQLAlchemy Core and Alembic, one service at a time; connection timeouts and pooling. Started: shared engine and pool with statement and lock timeouts, used by the audit-log, provider, appointment and patient reads ([ADR 0001](docs/decisions/0001-shared-sqlalchemy-engine.md)) |
| 3. API enhancement | Pagination and search for REST lists |
| 4. Healthcare interoperability | HL7 version validation; consistent FHIR content types and errors; absolute Bundle entry URLs (Bundle link URLs stay relative) |
| 5. Security and audit foundations | Broader audit coverage; login rate limiting and other authentication hardening |
| 6. Frontend and clinical dashboard | Connect appointments and the integration and audit screens |
| 7. Local deployment | Zero-cost Docker Compose stack with least-privilege roles, file secrets, pinned images, backup and restore: built and verified locally. No cloud deployment (strict zero-cost budget; the AWS design is a hypothetical reference) |
| 8. Observability and reliability | Probe-based monitoring, load and fault-injection runs, a soak and runbook drills done locally; no application metrics (needs an approved dependency) and no alert notification |
| 9. Portfolio presentation | Demonstration environment and script, browser and automated accessibility checks, self-assessments and diagrams; screen-reader and other human checks not done |

The detailed, current roadmap is [docs/roadmap.md](docs/roadmap.md).

## License

A license has not yet been selected. The repository is not currently offered under an
open-source license.

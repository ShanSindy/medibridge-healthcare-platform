# Architecture

How the current MediBridge code is put together. It describes what exists today; planned
changes are listed in the [roadmap](../README.md#roadmap). The system-level diagram is in
the [README](../README.md#architecture); this page adds module responsibilities and the
request, HL7 and FHIR flows.

## Application composition

`main.py` creates the FastAPI application (`main:app`), registers one exception handler
(request-validation errors under `/fhir/` become FHIR `OperationOutcome` responses; all
other paths keep FastAPI's default) and includes eight routers. There is no middleware
and no CORS configuration. The lifespan does no startup work (no database connection,
migration or seeding); at shutdown it closes the shared database engine's idle
connections, if a request ever created the engine.

| Router module | Operations | Persistence path |
|---|---|---|
| [routers/system.py](../routers/system.py) | `GET /`, `GET /health`, `GET /ready` (database readiness, [readiness.py](../readiness.py)) | `readiness` → shared engine, read-only |
| [routers/auth.py](../routers/auth.py) | login, current user, admin check | `auth_service` → `user_service` |
| [routers/audit_logs.py](../routers/audit_logs.py) | `GET /audit-logs` (optional exact filters, created-time bounds, paging) | `audit_service` (shared SQLAlchemy engine) |
| [routers/patients.py](../routers/patients.py) | Patient CRUD and the directory list search (filters and paging, `X-Total-Count`) | Reads: `patient_service` (shared SQLAlchemy engine). Writes: SQLAlchemy Core in `db_engine.write_transaction()` in the handlers, audit rows via `audit.log_audit_event` on the same connection |
| [routers/providers.py](../routers/providers.py) | Provider CRUD and the directory list search (filters and paging, `X-Total-Count`) | `provider_service` (reads and writes on the shared SQLAlchemy engine) |
| [routers/appointments.py](../routers/appointments.py) | Appointment create, read, list, update, cancel | `appointment_service` (reads and writes on the shared SQLAlchemy engine) |
| [routers/dashboard.py](../routers/dashboard.py) | `GET /dashboard/summary`, `GET /dashboard/trends` (aggregate counts, per-section visibility, one `as_of` per request) | `dashboard_service` (SQLAlchemy Core aggregation in one `db_engine.read_only_connection()` per request) |
| [routers/hl7.py](../routers/hl7.py) | `POST /hl7/adt`; `GET /hl7/messages` and `GET /hl7/inbound` (admin metadata) | `hl7_service` (with `hl7_tracking`), `message_store`; the lists read through `hl7_tracking.list_hl7_messages` and `message_store` |
| [routers/fhir.py](../routers/fhir.py) | CapabilityStatement, Patient, Practitioner, PractitionerRole | `patient_service` reads for Patient, identifier reads in `database.py` (both on the shared SQLAlchemy engine); `provider_service` reads (shared SQLAlchemy engine) for Practitioner and PractitionerRole |

Routers are plain `APIRouter` objects without prefixes or shared dependencies. Each
route declares its own access rule, and no router imports `main` or another router.
Tests enforce these rules (see
[development-and-testing.md](development-and-testing.md#api-contract-and-architecture-tests)).

## Supporting modules

| Module | Responsibility |
|---|---|
| [auth_dependencies.py](../auth_dependencies.py) | `get_current_user` (bearer token → active user), `require_roles`, `require_permission` |
| [permissions.py](../permissions.py) | Permission → roles mapping |
| [token_service.py](../token_service.py) | Issues and verifies HS256 access tokens; reads `JWT_SECRET_KEY` at import |
| [security.py](../security.py) | Argon2id hashing and verification |
| [auth_service.py](../auth_service.py) | Username and password check, including a dummy hash check for unknown users |
| [user_service.py](../user_service.py) | Create and look up users (shared engine; the provisioning CLI's insert runs on its own connection) |
| [provider_service.py](../provider_service.py), [appointment_service.py](../appointment_service.py) | SQL for providers and appointments |
| [patient_service.py](../patient_service.py) | Patient reads: list, lookup, and the filtered search (REST list and FHIR Patient search) with its page and total |
| [audit.py](../audit.py), [audit_service.py](../audit_service.py) | Write audit events (optionally inside the caller's transaction); read them |
| [hl7_parser.py](../hl7_parser.py), [hl7_service.py](../hl7_service.py), [hl7_tracking.py](../hl7_tracking.py), [hl7_ack.py](../hl7_ack.py), [message_store.py](../message_store.py) | Parse and validate ADT messages, write patients, track message IDs, build ACKs, record received messages |
| [fhir.py](../fhir.py) | Map database records to FHIR resources; build `OperationOutcome` |
| [database.py](../database.py) | Patient identifier reads (shared engine); `get_connection()`, a plain psycopg connection kept for `migrate.py` and test setup, not used by the application |
| [db_engine.py](../db_engine.py) | The shared SQLAlchemy engine: validated `DB_*` settings, one bounded connection pool per process |
| [db_errors.py](../db_errors.py) | Map named constraint violations to 404 or 409 responses, per endpoint; raise the native psycopg error where that is the contract |
| [models.py](../models.py) | Pydantic request and response models |
| [migrate.py](../migrate.py), [migrations/](../migrations) | Plain SQL schema migrations, applied in order and recorded in `schema_migrations` |
| [db_schema.py](../db_schema.py) | The schema as SQLAlchemy Core metadata, descriptive only and checked against the migrations ([ADR 0002](decisions/0002-schema-metadata-and-drift-check.md)); not used at runtime |
| [schema_inspection.py](../schema_inspection.py), [alembic/](../alembic) | Read-only schema and migration-state inspection; the Alembic environment and baseline revision, for fresh databases only ([ADR 0003](decisions/0003-alembic-baseline.md)); not used at runtime |
| [patients.py](../patients.py) | Legacy static list of synthetic patients; not used by the application |

## Data access

- **Connections.** All application database access uses SQLAlchemy Core on the shared
  engine (see [ADR 0001](decisions/0001-shared-sqlalchemy-engine.md)). The remaining
  native psycopg connections are intentional and outside the application's request path:
  - `migrate.py` applies the historical SQL migrations on `database.get_connection()` (psycopg
    3, no pool, no connection timeout). It is still how fresh databases are initialized and
    how existing databases are kept current: adopting an existing database into Alembic is
    not authorized ([ADR 0003](decisions/0003-alembic-baseline.md)), so it is retained
    unchanged. Tests also use `get_connection()` to set up and verify data.
  - The provisioning CLI and the demo seeding script open their own psycopg connections,
    described below. The Alembic environment builds its own short-lived engine from the
    same settings, and `schema_inspection.py` only takes a connection from its caller.
  - The audit-log read (`audit_service`), the provider reads (`provider_service`:
    list, lookup and search, also behind FHIR Practitioner and PractitionerRole) and the
    appointment reads (`appointment_service`: list with its optional patient, provider
    and status filters, and lookup) and the patient reads (`patient_service`: list,
    lookup and the FHIR Patient search, behind the REST patient routes and FHIR Patient;
    and the identifier reads in `database.py`) use the shared engine in `db_engine.py`: a bounded
    pool (by default 5 connections plus 5 overflow, a 10 s wait for a free connection, a
    10 s connect timeout), each connection tested before use. They read through
    `db_engine.read_only_connection()`: one transaction per call that PostgreSQL keeps
    read-only, never committed, rolled back when the connection returns to the pool.
  - Provider writes (create, update, delete) use `db_engine.write_transaction()`: one
    read-write transaction per write on the same pool, with the same timeouts, committed
    when the write succeeds and rolled back when it raises. A provider write that waits
    longer than the lock timeout, or runs longer than the statement timeout, fails as a
    plain 500 and changes nothing. The providers router maps the SQLAlchemy-wrapped
    integrity errors with `db_errors.raise_for_constraint()` to the same 409 responses as
    before (duplicate email; deleting a provider that has appointments); anything else
    propagates.
  - Appointment writes (create, update, cancel) use `db_engine.write_transaction()` the
    same way. PostgreSQL still enforces the overlap rule from migration 005 and the
    patient and provider foreign keys; the appointments router maps their wrapped
    integrity errors with `raise_for_constraint()` to the same 409 and 404 responses as
    before. An appointment write blocked beyond the lock timeout, running beyond the
    statement timeout, or waiting beyond the pool timeout for a connection is a plain
    500 that changes nothing.
  - User lookups (`user_service.get_user_by_username` for sign-in and `get_user_by_id`
    for every authenticated request) use `db_engine.read_only_connection()`, and
    `create_user` without a connection uses `db_engine.write_transaction()`. Their
    database errors are raised as the native psycopg errors alone, as before (the
    SQLAlchemy wrapper is discarded). Password hashing and verification run outside any
    database transaction. A pool timeout, a lock timeout or a statement timeout during
    sign-in or token validation is a plain 500, never an invalid-credentials 401.
  - The provisioning CLI (`provision_user.py`) is an intentional dedicated-connection
    exception, not an unfinished migration: it connects to an explicitly given target
    (never the process environment), verifies the connected database, role and port on
    that same connection, sets its own connect, lock and statement timeouts, inserts
    through `create_user(conn=...)` and classifies the commit outcome (rejected versus
    unknown, never retried). That path uses only native psycopg operations on the CLI's
    connection; it does not use `get_connection()` or the shared engine.
  - REST patient writes (create, update, delete) use `db_engine.write_transaction()`: the
    patient change and its success audit event (`audit.log_audit_event` with the
    transaction's connection) are written on one connection and commit together or not
    at all; the response is returned only after the commit. A rejected write (missing
    patient, patient with appointments) records no success event, and an audit-insert
    failure rolls the patient change back with a plain 500. Deleting a patient removes
    its identifiers through the foreign key's ON DELETE CASCADE, in the same statement.
    Lock, statement and pool timeouts are plain 500s that change nothing.
  - HL7 registration (ADT^A04) and update (ADT^A08) use `db_engine.write_transaction()`:
    the message tracking row, the MRN lookup and the patient and identifier inserts (or
    the patient update) run on one connection in one transaction, and the result, JSON or
    ACK AA, is returned only after the commit. Duplicate and already-registered messages
    commit their outcome as before; an A08 for an unknown MRN and any database failure
    roll everything back, the tracking row included, so the same control ID can be sent
    again. A concurrent registration of the same MRN is still recovered inside a
    savepoint and reported as `already_exists`. A lock or statement timeout rolls
    everything back and is a 500 or an ACK AE; temporary database unavailability,
    including a pool timeout, is a 503. A failed commit is a 500 or an ACK AE,
    without claiming whether it was applied (the sender can resend the message).
    The processed-message lookup (`hl7_tracking.get_processed_hl7_message`) reads through
    `db_engine.read_only_connection()`.
  - Audit events: with a caller's connection (SQLAlchemy inside `write_transaction()`, or
    psycopg) the event joins the caller's transaction and nothing is committed, rolled
    back or closed by the audit call; without one, the event is committed in its own
    `db_engine.write_transaction()` and a database error is raised as the native psycopg
    error, as before.
  - Every engine transaction starts with a transaction-local `statement_timeout` and
    `lock_timeout`: the configured limit (30 s and 5 s by default), or the session's own
    value where that is stricter (0, "disabled", never counts as stricter). They end
    with the transaction. They bound each statement's time in PostgreSQL and each wait
    for a lock; there is no deadline for a whole request or transaction of several
    statements, and they do not bound the wait for a free connection (pool timeout),
    the connect timeout, or a network stall. `get_connection()` connections, and so
    `migrate.py`, do not inherit this application-configured, transaction-local
    policy; existing PostgreSQL server or session timeout settings may still apply.
  - Patient and provider search (REST and FHIR) run their page and their total in one
    READ COMMITTED transaction: each statement sees the data committed when it starts, so
    a patient or provider added or removed in between can make the total disagree with the
    page.
  - The engine belongs to the process. It is created on first use, never at startup,
    and disposed at application shutdown; connections still checked out at that moment
    are not interrupted (see the ADR for the exact contract).
  - The pool limit applies per process and only to the engine. The engine can hold at
    most the number of worker processes × (pool size + overflow) connections; the
    application opens no other connections.
- **SQL.** All values are passed as query parameters. Patient and provider search (REST
  and FHIR) build their `WHERE` clause with SQLAlchemy Core expressions and bound
  parameters; the appointment list assembles its clause from fixed fragments in the code.
  User input never becomes SQL text.
- **Constraints.** The schema enforces foreign keys, uniqueness (provider email,
  username, user email, patient identifier, HL7 message ID), value checks, and an
  exclusion constraint against overlapping scheduled appointments for a provider
  (PostgreSQL `btree_gist`). The patient, provider and appointment routers translate the
  relevant violations into 404 or 409 responses through `db_errors`; unexpected
  violations remain server errors.
- **Audit.** Successful REST patient, provider and appointment writes, and successful HL7
  patient registrations and updates, write an audit event in the same transaction as the
  change. A reused HL7 control ID with different content records a failure event. Other failed,
  duplicate and no-op writes, reads, and logins are not audited
  ([security.md](security.md#known-limitations)).

## Authenticated request flow

Example: `POST /patients`. FastAPI resolves the route's dependencies before it validates
the request body, so authentication and authorization failures end the request before
the body is examined.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as routers/patients.py
    participant A as auth_dependencies
    participant DB as PostgreSQL

    C->>R: POST /patients, bearer token, JSON body
    R->>A: resolve dependencies
    A->>A: verify token signature, expiry and required claims
    alt token missing, invalid or expired
        A-->>C: 401 Invalid or missing authentication credentials
    else token valid
        A->>DB: look up user by token subject
        alt user not found or inactive
            A-->>C: 401 Invalid or missing authentication credentials
        else role lacks patients:write
            A-->>C: 403 Insufficient permissions
        else authorized
            R->>R: validate body against PatientCreate
            alt body invalid
                R-->>C: 422 validation errors
            else body valid
                R->>DB: one transaction: INSERT patient, INSERT audit event
                alt both statements succeed
                    DB-->>R: commit
                    R-->>C: 201 Patient
                else a statement fails
                    DB-->>R: rollback, neither row is kept
                    R-->>C: 500 Internal Server Error
                end
            end
        end
    end
```

Public routes (`/`, `/health`, `/ready`, `/fhir/metadata`, `/auth/login`) have no authentication
dependency. `/auth/me` needs only a valid token; `/auth/admin-check` checks the `admin`
role directly. All other routes check a named permission.

## HL7 ADT processing

```mermaid
flowchart TD
    req["POST /hl7/adt"] --> auth{"Valid token and<br/>patients:write?"}
    auth -- "no" --> e401["401 or 403, JSON"]
    auth -- "yes" --> ct{"Content-Type text/plain?"}
    ct -- "no" --> e415["415, JSON"]
    ct -- "yes" --> parse{"Structure valid?<br/>one MSH and one PID,<br/>control ID present"}
    parse -- "no" --> e400["400, JSON<br/>(no ACK: the message could not be parsed)"]
    parse -- "yes" --> version{"Standard delimiters,<br/>ADT^A04 or ADT^A08,<br/>MSH-12 exactly 2.5?"}
    version -- "no" --> ar
    version -- "yes" --> fields{"PID fields and<br/>sender MSH-3 and MSH-4 valid?"}
    fields -- "no" --> ar["400: JSON, or ACK AR if requested<br/>no patient change, refusal recorded"]
    fields -- "yes" --> receipt["Commit the receipt<br/>to the message store"]
    receipt --> track["Open one transaction<br/>record sender + control ID in hl7_messages"]
    track -- "recorded, same content" --> dup["status duplicate<br/>nothing new written"]
    track -- "recorded, different content" --> conflict["409: JSON, or ACK AR if requested<br/>audit event, record quarantined"]
    track -- "new ADT^A04" --> mrn{"MRN already registered?"}
    mrn -- "yes" --> exists["status already_exists<br/>message recorded, patient unchanged"]
    mrn -- "no" --> created["insert patient and MRN identifier<br/>commit, status created"]
    track -- "new ADT^A08" --> found{"patient with MRN?"}
    found -- "yes" --> updated["update patient<br/>commit, status updated"]
    found -- "no" --> notfound["rollback, refusal recorded<br/>400: JSON, or ACK AR if requested"]
    track -- "unexpected error" --> ae["rollback<br/>500, or ACK AE if requested"]
    dup --> ok["200: JSON result,<br/>or ACK AA if requested"]
    exists --> ok
    created --> ok
    updated --> ok
    ok -.- audit["Successful registrations and updates write an audit event in the same transaction"]
```

"If requested" means the request's `Accept` header contains `application/hl7-v2`. The
MSH-12 must be exactly `2.5`; a missing or other version is rejected before any write
(AR if requested). Field mappings, ACK format and limitations are in
[interoperability.md](interoperability.md#hl7-v2-adt-intake).

## FHIR request handling

```mermaid
flowchart TD
    meta["GET /fhir/metadata<br/>public"] --> cs["CapabilityStatement<br/>application/fhir+json"]

    rq["GET /fhir/Patient, /fhir/Practitioner, /fhir/PractitionerRole<br/>and /{id} reads"] --> auth{"Valid token and permission?<br/>Patient: patients:read<br/>Practitioner, PractitionerRole: providers:read"}
    auth -- "no" --> plain["401 or 403<br/>plain JSON, not OperationOutcome"]
    auth -- "yes" --> params{"Valid parameters?<br/>numeric id, _count 1 to 100, _offset 0 or more"}
    params -- "no" --> oo422["422 OperationOutcome, code invalid<br/>application/fhir+json"]

    params -- "Patient" --> psql["patient_service<br/>identifiers from database.py"]
    params -- "Practitioner, PractitionerRole" --> svc["provider_service"]
    psql --> pmap["fhir.patient_to_fhir"]
    svc --> rmap["fhir.provider_to_fhir<br/>fhir.provider_to_practitioner_role"]

    pmap --> pout{"read or search"}
    rmap --> rout{"read or search"}
    pout -- "read, not found" --> oo404["404 OperationOutcome, code not-found<br/>application/fhir+json"]
    rout -- "read, not found" --> oo404
    pout -- "read" --> pres["Patient<br/>application/fhir+json"]
    pout -- "search" --> pbundle["searchset Bundle<br/>application/fhir+json"]
    rout -- "read" --> rres["Practitioner or PractitionerRole<br/>application/fhir+json"]
    rout -- "search" --> rbundle["searchset Bundle<br/>application/fhir+json"]
    pbundle -.- links["Bundle: total, absolute entry fullUrl,<br/>relative self, next and previous links"]
    rbundle -.- links
```

## Frontend

The React dashboard in [frontend/](../frontend) is a separate Vite application. Pages
call only `src/services/`, which return either bundled synthetic data (demo mode) or
backend responses (API mode, Dashboard, Patients and Providers only). In development the
Vite server proxies `/api/*` to the backend because the backend has no CORS
configuration. Details: [frontend/README.md](../frontend/README.md).

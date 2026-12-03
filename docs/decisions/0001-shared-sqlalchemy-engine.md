# ADR 0001: A shared SQLAlchemy engine, adopted one service at a time

Status: proposed (Phase 2, first slice). Date: 2026-11-23.

## Context

Before this change every database operation called `database.get_connection()`, which
opens a new psycopg 3 connection with no pool and no timeout (29 call sites in routers,
services and `migrate.py`; 28 after this change). The connection's `with` block commits
when it ends normally and rolls back when an exception escapes. Several modules depend on
that exact contract:

- HL7 registration uses savepoints (`conn.transaction()`) and relies on READ COMMITTED.
- Patient writes pass their connection to `audit.log_audit_event` so that the change and
  its audit row commit together.
- `tests/test_pg_concurrency.py` wraps `get_connection` and expects every call to open a
  fresh connection that picks up the test's `PGOPTIONS` lock and statement timeouts.

Phase 2 aims at SQLAlchemy 2 Core with a small, bounded pool and explicit transactions,
without a rewrite in one step.

## Decision

1. Add `db_engine.py`: one SQLAlchemy engine per process, built on first use from the
   `DB_*` settings, with a `QueuePool` (default 5 + 5 overflow, 10 s wait), a 10 s connect
   timeout, a pre-use liveness check, and statement parameters hidden from SQLAlchemy's
   error messages and statement log (`hide_parameters`).
2. Move exactly one consumer, `audit_service.get_audit_logs`, to the engine. It is
   read-only, owns its connection and shares no transaction with other code. Its SQL is
   unchanged apart from named bind parameters. It runs in a transaction that PostgreSQL
   itself keeps read-only (`postgresql_readonly`).
3. Leave `database.get_connection()` and every other caller unchanged.
4. Lifecycle: the application's lifespan (`main.lifespan`) disposes the engine at
   shutdown; the test harness disposes it before it drops the session database.

## Engine ownership and lifecycle

The engine belongs to the process, held in `db_engine`, not to the FastAPI application
object or a request. Services call `get_engine()` directly; giving the application
ownership (for example `app.state`) would mean passing the application or request into
every service, which is the dependency-injection change this slice avoids.

| Event | Behaviour |
|---|---|
| Import, application startup | Nothing. No engine object, no connection, no migration, seeding or provisioning module loaded (asserted by `tests/test_router_architecture.py`: importing `main` in a fresh interpreter, and running the lifespan) |
| First `get_engine()` | Builds the engine under a lock. Building opens no connection, so the lock is never held while waiting for the database |
| Application shutdown | `main.lifespan` calls `dispose_engine()`: idle pooled connections are closed and the engine is forgotten. Never creates an engine; a no-op if none exists |
| Repeated lifespans in one process (tests) | Each shutdown disposes whatever engine exists then; the next use builds a new one. (`uvicorn --reload` starts a new process instead) |
| Test session end | `DisposableDatabase.drop()` disposes the engine before `DROP DATABASE ... WITH (FORCE)`, only for the session database |
| Error during dispose | Not swallowed. The lifespan reports `lifespan.shutdown.failed` and re-raises. The test drop still runs its identity-checked drop (which ends any connection left open), then records and raises the error |

What `dispose_engine()` does not do (checked with SQLAlchemy 2.1.9):

- It does not interrupt a connection that is checked out. When that connection's block
  ends, the connection goes back to the discarded pool and is closed only when that pool
  is garbage-collected.
- Code that obtained the engine before the call and connects afterwards gets a connection
  from a new pool of the old engine, which nothing disposes.

So the supported contract is: dispose when no database work is in progress. Uvicorn runs
the lifespan shutdown after it stops accepting connections and has waited for open
requests. Two cases fall outside the contract, and their connections end when the process
exits:

- A forced exit (a second Ctrl+C) skips the lifespan shutdown, so nothing is disposed.
- If a graceful-shutdown timeout is set and expires, uvicorn cancels request tasks, but
  synchronous endpoints keep running in threadpool threads and may still hold, or later
  take, connections.

No extra locking is added for these cases: it would have to block shutdown on database
work.

## Transaction and connection ownership (engine path)

| Question | Answer |
|---|---|
| Who creates the connection | `get_engine().connect()` or `.begin()`, in the function that does the work |
| Who owns the transaction | The same `with` block. Nothing outside it commits or rolls back |
| Commit | Only `begin()` blocks, when they end without an exception. `connect()` never commits |
| Rollback | `begin()` on an exception; the pool on every check-in (`reset_on_return`), so no connection is handed out mid-transaction |
| Read-only reads | The audit read sets `postgresql_readonly`, so PostgreSQL refuses writes (SQLSTATE 25006). The pool resets the setting before the connection is reused |
| Release | End of the `with` block, normal or exceptional. A connection the server closed is detected before reuse and replaced |
| Retries | None |
| Pool exhausted | The caller waits up to `DB_POOL_TIMEOUT_SECONDS`, then gets `sqlalchemy.exc.TimeoutError` (a 500 response) |
| Threads | The pool is thread-safe; a connection is used by one thread at a time, inside one block |

## Configuration contract

- `DB_HOST`, `DB_PORT`, `DB_NAME` and `DB_USER` are required; blank counts as missing.
  The documentation and `.env.example` already listed them as required, and CI and the
  test harness set them. `get_connection()` instead passes a missing value to libpq as
  `None`, so libpq chooses its own default host, port, database or user (from `PG*`
  variables or built-in defaults). The engine refuses to start instead: a missing setting
  must not silently select another database. The explicit settings take precedence over
  `PGHOST`, `PGPORT`, `PGDATABASE` and `PGUSER` (tested for the first three). Other libpq
  variables still apply on both connection paths, for example `PGHOSTADDR` (which can
  send the connection to another address), `PGSERVICE`, `PGOPTIONS` and `PGSSLMODE`.
  The test harness refuses inherited `PGHOSTADDR`, `PGSERVICE` and `PGOPTIONS` and checks
  the address its own create, clean and drop connections reached. Outside tests the process
  environment is trusted; hardening the application's connections against these
  variables is a separate decision.
- `DB_PASSWORD` is optional, as before: absent or empty means libpq's own sources (a
  password file) or password-less authentication. `DB_HOST` may be a Unix-socket
  directory. Values are passed to the driver as separate arguments, never parsed as URL
  or connection-string syntax.
- `DB_PORT` must be one port number. A multi-host list such as `5432,5433`, which libpq
  accepts through `get_connection()`, is rejected; it was never documented.
- Pool settings: whole ASCII numbers only. Size 1–50, overflow 0–50, timeouts 1–300 s.
  The lower bounds exclude SQLAlchemy's "no limit" values (size 0, overflow -1). The upper
  bounds catch misconfiguration: 50 + 50 is PostgreSQL's whole default `max_connections`
  (100) for one process.
- Errors name the setting, never its value.

## Connection totals

The pool bounds only the engine's connections, and only per process. The most connections
MediBridge can hold is the number of worker processes × (`DB_POOL_SIZE` +
`DB_POOL_MAX_OVERFLOW`), plus every connection opened through `get_connection()`, which is
unbounded, plus administrative tools. There is no global limit of 10.

## Errors and sensitive data

- Database errors propagate as SQLAlchemy `DBAPIError` subclasses; the psycopg error is in
  `.orig`. Nothing on the audit-read path catches them, so the response is FastAPI's plain
  `500 Internal Server Error`, as before.
- `hide_parameters` removes bound parameter values from SQLAlchemy's error messages and
  its statement log. It does not hide the SQL text, or messages PostgreSQL writes itself:
  for example a unique-violation `DETAIL` names the duplicate key value, and an invalid
  input error quotes the input. The same is true on the psycopg path today.
- Connection errors do not include the password.
- Statement and lock timeouts were added in the second slice (see the amendment
  below). There is still no network read timeout and no TCP keepalive setting: a call on
  a connection whose server stops responding can still wait for the operating system's
  TCP timeout.

Before write paths move to the engine:

- `db_errors.raise_for_constraint` must read the constraint name from
  `IntegrityError.orig`, and handlers that catch psycopg errors must catch the SQLAlchemy
  wrappers.
- Unhandled errors must keep producing a plain 500, and server logs must be treated as
  possibly containing data from PostgreSQL's own messages.

## Alternatives considered

- **Engine only, no consumer.** Smallest diff, but it adds a dependency and code that
  nothing runs in production, so its behaviour would be unproven.
- **Pool behind `get_connection()`.** One change gives every service pooling, but it
  alters the contract above for all of them at once: session settings persist across
  uses, connect errors move to check-out, and the concurrency tests' per-connection
  timeouts stop applying. Too broad for one reviewable step.
- **A repository layer over psycopg first.** Adds an abstraction that the SQLAlchemy
  migration would replace.
- **`psycopg_pool`.** Matches the current contract closely, but services moving to
  SQLAlchemy Core would then need a second pool or a second migration.
- **Engine owned by the application object.** Rejected above (would need dependency
  injection through every service).

## Consequences

- Two connection paths exist until the remaining services move.
- New runtime dependency: SQLAlchemy 2.1.9 (its only requirement, `typing-extensions`, was
  already installed through Pydantic; no greenlet).
- The application now has shutdown work. The architecture test that asserted "no startup
  or shutdown work" now asserts no startup work, no engine or connection during the
  lifespan when none exists, and no migration, seeding or provisioning modules imported
  by `main`.

## Open questions for later slices

- The HL7 endpoint is `async` and calls the synchronous services directly, so database
  waits there block the event loop. That is true today; it matters more once those
  services wait on a bounded pool.

## Amendment: provider reads and transaction timeouts (Phase 2, second slice)

Status: proposed. Date: 2026-11-24.

- **Second consumer.** `provider_service` reads (`get_all_providers`,
  `get_provider_by_id`, `search_providers`, also used by FHIR Practitioner and
  PractitionerRole) moved to the engine. Their SQL is built with SQLAlchemy Core
  (`select()` on a lightweight `table()` of the selected columns; no ORM, no schema
  metadata), with every value bound. Results, order, totals, keys and value types are
  unchanged (tests compare them with the old SQL). Provider writes stay on
  `get_connection()`, so the router's psycopg constraint handling is untouched.
- **One read helper.** `db_engine.read_only_connection()` gives a pooled connection in a
  PostgreSQL read-only transaction. Both consumers use it; reads never commit.
- **Transaction timeouts.** Before more traffic moved onto the bounded pool, every engine
  transaction got a `statement_timeout` and a `lock_timeout`, each the stricter of a
  configured limit (`DB_STATEMENT_TIMEOUT_SECONDS`, default 30 s, 1-300;
  `DB_LOCK_TIMEOUT_SECONDS`, default 5 s, 1-60) and the session's current value. A
  session value of 0 means disabled and never counts as stricter. So the engine never
  weakens a stricter limit already in force (from PGOPTIONS, a role or database setting),
  and always applies its own where there is none.
  - An engine `begin` listener applies them in one statement before the transaction's
    first query. It reads the session's current values from `pg_settings.setting`, an
    integer in milliseconds for both settings (asserted by a test), so no unit strings
    such as `500ms` or `1min` are parsed, and sets the result with
    `set_config(..., true)`, the equivalent of `SET LOCAL`. The statement always returns
    exactly one row, so a missing setting cannot silently skip the policy. The values end with the transaction, committed or rolled
    back, and the session's own values apply again. The cost is one extra round trip per
    transaction.
  - The timeouts apply per statement and per lock wait. There is no deadline for a
    whole request: a transaction of several statements (search runs two) can take longer
    than one timeout, and the pool wait, connection setup and network stalls come on
    top. They do not apply under AUTOCOMMIT, which nothing uses: `set_config(..., true)`
    has no effect outside a transaction.
  - If applying them fails (for example on a broken connection), the error is raised
    where the transaction begins: by the first statement in a `connect()` block, or by
    `begin()` itself. That Connection must not be reused, because SQLAlchemy leaves it
    without a transaction: leave the block, as every caller does, and the pool rolls the
    connection back or replaces it.
  - 30 s and 5 s are starting values, not measured under load. The reads touch small
    tables (provider search is a full scan with prefix ILIKE), and a read waiting on a
    lock is normally waiting for DDL or a TRUNCATE, which should not take seconds.
  - Zero ("no limit") is refused. Nothing retries a cancelled statement; the error
    propagates (SQLSTATE 57014 for a statement timeout, 55P03 for a lock timeout,
    wrapped as `sqlalchemy.exc.OperationalError`) and the request fails with a plain 500.
  - `get_connection()` connections, and so every write, keep their current behaviour
    until they move: they do not inherit this application-configured, transaction-local
    policy, though existing PostgreSQL server or session timeout settings may still
    apply.
- **Unchanged isolation.** Provider search runs its page and count in one READ COMMITTED
  transaction, as before; they can disagree if providers change in between. A stronger
  isolation level was not introduced.

## Amendment: appointment reads (Phase 2, third slice)

Status: proposed. Date: 2026-11-25.

- `appointment_service.get_all_appointments` (optional patient, provider and status
  filters, ordered by start time then id) and `get_appointment_by_id` moved to the engine
  the same way as the provider reads: Core `select()` on a lightweight `table()`, bound
  values, `read_only_connection()`, and the engine's timeout policy unchanged. Results,
  order, keys and value types are unchanged; tests with fixed expected results passed
  against the old code before the change. What does change is that these reads now
  run under the engine's transaction-local statement and lock timeouts. A statement
  that exceeds its effective statement timeout fails, and the existing API error
  handling returns a plain 500 for that unhandled database error. Statement and lock
  timeouts do not establish a deadline for a whole transaction or HTTP request.
- Appointment writes (create, update, cancel) stay on `get_connection()`. They do not
  inherit the shared engine's application-configured, transaction-local statement and
  lock timeout policy; existing PostgreSQL server or session timeout settings may still
  apply. No write calls a read, so no transaction was split. The overlap rule stays a PostgreSQL exclusion
  constraint (migration 005), with its 409 translation in the router unchanged.

## Amendment: patient reads (Phase 2, fourth slice)

Status: proposed. Date: 2026-11-25.

- The patient reads were inline SQL in the route handlers, so this slice adds a service:
  `patient_service.get_all_patients`, `get_patient_by_id` and `search_patients`, on the
  engine the same way as the provider reads. The REST list and lookup and the FHIR
  Patient read and search call it; HTTP status codes, permissions, FHIR serialization
  (`fhir.py`), Bundle links and `OperationOutcome` responses stay in the routers,
  unchanged. `database.get_patient_identifiers` and `get_identifiers_for_patients` moved
  to the engine in place, so their callers are unchanged.
- Search keeps its semantics: case-insensitive prefix matches with `%`, `_` and
  backslash matched literally, and an `EXISTS` test for `identifier` (`system|value`,
  split at the first `|`, or a value alone), so a patient with several matching
  identifiers is returned and counted once. The page and the total run in one read-only
  READ COMMITTED transaction, as before, so they can disagree if patients change in
  between. The identifiers for a read or a page are read afterwards in a separate
  transaction, as before (separate connections then); nothing was merged into one
  snapshot.
- The bulk identifier read binds the ids as one `BIGINT[]` array (`patient_id =
  ANY(...)`), still one query per page, and still opens no connection for an empty
  page.
- As for the earlier slices, these reads now run under the engine's transaction-local
  statement and lock timeouts; a statement that exceeds its effective timeout fails and
  the request returns a plain 500. This is not a deadline for a whole request.
- Patient writes (REST create, update, delete with their audit events) and HL7
  registration and update stay on `get_connection()`. The MRN lookup inside the HL7
  registration transaction (`hl7_service._patient_id_for_mrn`) must see that
  transaction's own work, so it stays on the transaction's cursor. No write calls one
  of the migrated reads.

## Amendment: write infrastructure (Phase 2, Milestone 7)

Status: proposed. Date: 2026-11-26.

- `db_engine.write_transaction()` is the one way engine code will write: a pooled
  connection in one read-write transaction with the same statement and lock timeouts as
  the reads. The block owns the transaction: it commits when the block ends normally and
  rolls back when an exception escapes, which propagates unchanged. Through the
  SQLAlchemy connection it yields, the transaction cannot end early: engine listeners on
  `commit` and `rollback` raise `TransactionOwnershipError` before anything reaches
  PostgreSQL, and the whole block rolls back, so its writes commit all together or not at
  all. Savepoints work inside it. Ending the transaction behind SQLAlchemy's back (the raw
  driver's `commit()`, or `COMMIT` sent as SQL) is unsupported: it is only detected at
  the end of the block (the transaction id changed), which then raises and rolls back
  what followed, but what the bypass committed stays. That check reads
  `pg_current_xact_id()`, so every block gets a transaction id, even one that writes
  nothing. After a refusal or any other error the transaction is also rolled back at the
  driver level, and a connection that cannot be cleaned is invalidated rather than
  returned to the pool. Blocks do not nest. No service writes through it yet; services move
  in later milestones.
- `db_errors` reads the SQLSTATE and constraint name from psycopg errors directly or
  through SQLAlchemy's `.orig`, so `raise_for_constraint()` keeps the existing 404 and
  409 mappings for engine writes. Only integrity violations (SQLSTATE class 23) whose
  constraint is in the endpoint's mapping become client errors; everything else is
  re-raised unchanged, and the HTTP error carries only the mapped detail.
- Optional `DB_KEEPALIVES*` settings pass libpq TCP keepalive parameters (validated
  ranges; unset keeps the defaults). Keepalives let the operating system notice a dead
  peer on an idle connection; they are not a read timeout for a statement in progress.
- Limitation: `hide_parameters` keeps bound values out of SQLAlchemy's messages, but
  PostgreSQL's own error detail (for example `Key (email)=(...) already exists`) can
  still name a value. It never reaches clients (mapped errors carry fixed text, unknown
  ones become a plain 500) but can reach server logs.

## Amendment: provider writes (Phase 2, Milestone 8)

Status: proposed. Date: 2026-11-27.

- `create_provider`, `update_provider` and `delete_provider` run their single INSERT,
  UPDATE or DELETE with RETURNING as SQLAlchemy Core statements in
  `db_engine.write_transaction()`, on the `providers` table object the reads already use.
  Each result is read in full inside the block and returned as a plain dictionary (or
  `None` / `False`), with the same keys, order and values as before.
- The providers router catches SQLAlchemy's `IntegrityError` instead of psycopg's
  `UniqueViolation`, `ForeignKeyViolation` and `RestrictViolation`.
  `raise_for_constraint()` still maps only `providers_email_key` (create, update) and
  `appointments_provider_id_fkey` (delete) to their 409s and re-raises everything else,
  so the responses are unchanged.
- Consequences: provider writes now use the engine's pool (waiting at most the pool
  timeout for a connection) and its statement and lock timeouts (30 s and 5 s by
  default). A provider write blocked by another transaction for longer than the lock
  timeout now fails with a plain 500 and changes nothing, where it used to wait without
  a limit. Bound values no longer appear in SQLAlchemy's error messages
  (`hide_parameters`); PostgreSQL's own error detail still can (see Milestone 7).
- Appointment, patient, audit, user and HL7 writes stay on `get_connection()`.

## Amendment: appointment writes (Phase 2, Milestone 9)

Status: proposed. Date: 2026-11-28.

- `create_appointment`, `update_appointment` and `cancel_appointment` run their single
  INSERT or UPDATE with RETURNING as SQLAlchemy Core statements in
  `db_engine.write_transaction()`, on the `appointments` table object the reads already
  use. Each result is read in full inside the block and returned as a plain dictionary
  (or `None` for a missing appointment), with the same keys, order and values as before.
  Create still leaves `status` and `created_at` to the column defaults; an update still
  replaces the times, status and reason (an omitted reason becomes NULL); cancel still
  sets only the status, whatever it was.
- The appointments router passes integrity errors, wrapped or native, to
  `raise_for_constraint()`: the patient and provider foreign keys map to their 404s and
  the overlap exclusion constraint to its 409, on create; the overlap constraint to its
  409 on update. Anything else is re-raised unchanged, so the responses are unchanged.
- Consequences: appointment writes now use the engine's pool and its statement and lock
  timeouts (30 s and 5 s by default). A write blocked longer than the lock timeout, by a
  row lock or by an uncommitted overlapping booking the exclusion check must wait for, now
  fails as a plain 500 and changes nothing, where it used to wait with no
  application-level limit (server or session timeouts could still apply). Likewise a
  write that runs longer than the statement timeout (SQLSTATE 57014), or that waits
  longer than the pool timeout for a free connection (10 s by default), is a plain 500.
- Patient, audit, user and HL7 writes stay on `get_connection()`.

## Amendment: user data access (Phase 2, Milestone 10)

Status: proposed. Date: 2026-11-29.

- `get_user_by_username` and `get_user_by_id` run as SQLAlchemy Core SELECTs in
  `db_engine.read_only_connection()`; `create_user` without a connection runs its INSERT
  with RETURNING in `db_engine.write_transaction()`. Keys, order and values of the returned
  dictionaries are unchanged, and lookup by id still never returns the password hash.
- Exception contract kept: database errors from these functions are raised as the native
  psycopg errors (UniqueViolation, CheckViolation, LockNotAvailable and so on, with their
  diagnostics) alone; SQLAlchemy's wrapper is discarded, so no second copy of the message
  appears in tracebacks. Existing callers and tests that inspect them are unaffected;
  SQLAlchemy's own non-driver errors (for example the pool timeout) are new and propagate
  as they are.
- Limitation, unchanged from before: PostgreSQL's DETAIL for a CHECK or NOT NULL violation
  of `users` contains the failing row, including the Argon2id hash (never the password).
  `hide_parameters` cannot remove it. No API creates users, and the provisioning CLI
  reports only the SQLSTATE; such errors must not be logged or shown verbatim.
- Password hashing (Argon2id) and verification stay outside database transactions.
- The provisioning CLI keeps its dedicated, explicitly targeted and verified psycopg
  connection and its commit-outcome classification; `create_user(conn=...)` runs a plain
  psycopg INSERT in the caller's transaction and never touches the shared engine. It does
  not depend on `database.get_connection()`.
- Consequences: sign-in and token validation now use the engine's pool (waiting at most
  the pool timeout) and its statement and lock timeouts. A database failure there is a
  plain 500, not an invalid-credentials response; previously these calls could wait
  without an application-level limit.
- Patient, audit and HL7 writes stay on `get_connection()`. This supersedes the earlier
  amendments' statements that user writes stay on `get_connection()`.

## Amendment: patient writes and atomic auditing (Phase 2, Milestone 11)

Status: proposed. Date: 2026-12-01.

- The REST patient create, update and delete run their single INSERT, UPDATE or DELETE
  with RETURNING as SQLAlchemy Core statements in `db_engine.write_transaction()`, on the
  `patients` table object of `patient_service`, with the same responses as before.
- Atomic auditing is kept: `audit.log_audit_event(connection=conn)` now also accepts the
  write transaction's SQLAlchemy connection and inserts the success event on it, so the
  patient change and its audit event commit together or not at all (one connection, one
  transaction owner). Its psycopg-connection and standalone modes are unchanged; no audit
  event type, actor, resource or detail changes, and no failure events are added.
- The delete's foreign-key mapping (409 for a patient with appointments) now receives
  SQLAlchemy's wrapped error; `raise_for_constraint()` maps it by constraint name as before.
- Consequences: patient writes use the engine's pool and its statement and lock timeouts;
  a write blocked beyond them is a plain 500 that changes nothing and records no event.
  A failed commit is reported as a 500 without claiming whether it was applied.
- HL7 writes and standalone audit events stay on `get_connection()`.

## Amendment: HL7 transactions (Phase 2, Milestone 12)

Status: proposed. Date: 2026-12-02.

- HL7 registration (ADT^A04) and update (ADT^A08) run in `db_engine.write_transaction()`
  as SQLAlchemy Core statements: the message tracking insert (ON CONFLICT DO NOTHING on
  the sender and control ID), the MRN lookup, and the patient and identifier inserts or
  the patient update share one connection and one transaction, as they shared one
  `get_connection()` transaction before. The tracking row and the patient change commit
  together or not at all.
- What commits is unchanged: a duplicate message and an already-registered MRN commit
  (so a replay is a duplicate); an A08 for an unknown MRN raises ValueError (400 or ACK
  AR) and rolls the tracking row back. No tracking or failure row is written outside the
  transaction, before or after.
- The concurrent-registration recovery is kept: the patient and identifier inserts run in
  a savepoint (`conn.begin_nested()`), and only a unique violation of
  `unique_patient_identifier` (read from SQLAlchemy's wrapped error with `db_errors`) is
  recovered by re-reading the MRN under READ COMMITTED. Every other error propagates and
  rolls back the whole transaction.
- The processed-message lookup (`hl7_tracking.get_processed_hl7_message`, no production
  caller) reads through `db_engine.read_only_connection()`.
- Consequences: HL7 processing uses the engine's pool and its statement and lock timeouts.
  A message blocked beyond them (for example by another transaction registering the same
  MRN or sending the same control ID for longer than the lock timeout) is a 500 or ACK AE
  that changes nothing; previously it waited without an application-level limit. A
  failed commit is reported the same way, without claiming whether it was applied; the
  sender can resend the message, which is then processed or reported as a duplicate.
  Database errors now reach the router as SQLAlchemy wrappers (parameters hidden); the
  responses are unchanged.
- Standalone audit events and `migrate.py` stay on `get_connection()`.

## Amendment: legacy connection retirement (Phase 2, Milestone 13)

Status: proposed. Date: 2026-12-02.

- Standalone audit events (`audit.log_audit_event` without a connection; no production
  caller) are written in `db_engine.write_transaction()`. Their contract is kept: the
  same row, None returned, validation before any database work, and the native psycopg
  error on failure. The wrapper-discarding helper used by user data access since
  Milestone 10 moves unchanged to `db_errors.native_errors()` and serves both. The modes
  with a caller's connection are unchanged.
- With this, no application module calls `database.get_connection()`; a test enforces it.
- Retained, not retired: `database.get_connection()` and `migrate.py`. `migrate.py` applies
  the historical migrations, is how fresh databases are initialized and existing ones kept
  current, and builds every test session database; Alembic adoption of existing databases
  is not authorized (ADR 0003). Tests use `get_connection()` for setup and verification.
  The provisioning CLI and `seed_demo_data.py` keep their own intentional psycopg
  connections; the Alembic environment builds its own short-lived engine, and
  `schema_inspection.py` takes its caller's connection.
- Consequences: standalone audit events use the engine's pool and its statement and lock
  timeouts; an exhausted pool raises SQLAlchemy's pool TimeoutError (not a psycopg
  error), which the previous per-call connection could not produce, and a missing
  `DB_HOST`, `DB_PORT`, `DB_NAME` or `DB_USER` raises `DatabaseConfigurationError` instead
  of falling back to libpq defaults (see the engine settings above).

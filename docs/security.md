# Security and data handling

What security controls MediBridge implements today, and what it does not do. This page
describes the code; it is not a security assessment, penetration test or regulatory
review.

## Safety boundary

MediBridge is a portfolio and educational healthcare simulation intended exclusively for
synthetic data. It has not been certified for clinical use or assessed for HIPAA
compliance. Do not enter real patient information or deploy it for clinical operations.

All sample records in the repository, the frontend demo data and the documentation
examples are fictional. Use obviously fictional names and identifiers, and reserved
domains such as `example.org`, for any data you create.

## Authentication

- **Tokens.** `POST /auth/login` issues an HS256-signed JWT ([token_service.py](../token_service.py)).
  Verification requires the `sub`, `cv`, `iat`, `nbf`, `exp` and `type` claims, accepts only
  `type: access` and a positive numeric subject, and allows 5 seconds of clock skew.
  The `cv` claim is the account's credential version when the token was issued. A request
  is accepted only while that version is still the account's current version, so password
  rotation, deactivation and reactivation refuse every token issued before the change. The
  refusal is the same 401 as for any other invalid token.
  The signing key comes from `JWT_SECRET_KEY` and must be at least 48 characters, or the
  application does not start. Tokens expire after `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`
  (default 30).
- **Passwords** are hashed with Argon2id using argon2-cffi's defaults
  ([security.py](../security.py)). There is no password-strength policy.
- **Unknown usernames.** Login runs a dummy Argon2 verification when the username does not
  exist, so that response times differ less between unknown users and wrong passwords.
  This reduces a timing signal; it does not prove that usernames cannot be enumerated.
  Both cases return the same `401` message.
- **Account status.** Inactive accounts cannot sign in, and every authenticated request
  reloads the user from the database: a deactivated account's existing token stops
  working immediately, and role changes take effect on the next request.
- **Transport.** The development server uses plain HTTP. Tokens are bearer tokens sent
  in the `Authorization` header; the dashboard keeps them in memory only.

## Authorization

Roles: `admin`, `clinician`, `scheduler`, `viewer` (also enforced by a database `CHECK`).
Routes check permissions mapped to roles in [permissions.py](../permissions.py):

| Permission | admin | clinician | scheduler | viewer |
|---|:-:|:-:|:-:|:-:|
| `patients:read` | ✓ | ✓ | ✓ | |
| `patients:write` | ✓ | ✓ | | |
| `providers:read` | ✓ | ✓ | ✓ | ✓ |
| `providers:write` | ✓ | | | |
| `appointments:read` | ✓ | ✓ | ✓ | |
| `appointments:write` | ✓ | | ✓ | |
| `audit:read` | ✓ | | | |
| `users:manage` | ✓ | | | |

`users:manage` is defined but no route uses it; there are no user-management endpoints.
Public routes: `/`, `/health`, `/ready`, `/fhir/metadata`, `/auth/login`. `/auth/me` requires any
valid token, and `/auth/admin-check` checks the `admin` role directly. The full
route-by-route table is in [api.md](api.md#operations-and-access). Authorization is
enforced by the backend; the dashboard does not hide features by role beyond showing the
backend's access-denied responses.

## Data protection in the application

- **SQL injection.** All values reach PostgreSQL as query parameters. Queries with
  optional filters assemble their `WHERE` clause only from fixed fragments in the code.
- **Input validation.** Pydantic models validate request bodies (lengths, enumerations,
  dates, timezone-aware appointment times). HL7 messages are validated before any write.
- **Database constraints** enforce referential integrity, uniqueness, allowed values and
  non-overlapping scheduled appointments; conflicts are reported as `404` or `409`
  without exposing database details.
- **Audit events.** Each successful REST patient, provider and appointment write, and each
  successful HL7 patient registration (A04) or update (A08), writes an `audit_logs` row in
  the same transaction as the change: if the audit insert fails, the change is rolled back.
  The actor is the authenticated caller (for HL7, the authenticated submitter), never a
  guessed identity. Duplicate, unchanged (no-op) and failed writes record no event, except a reused HL7 control ID with different content (`hl7.control_id_conflict`), an identity refusal or a held update (`hl7.update_held`). Event
  details hold only the source and HL7 message type; no patient demographics, message
  content or credentials are stored. Administrators read events through `GET /audit-logs`.
- **Secrets.** Configuration comes from `.env`, which is git-ignored; the repository
  contains only placeholder examples. Frontend `VITE_*` variables are compiled into the
  browser bundle and must never contain secrets.

## HL7 source identity

An HL7 message is applied only when an operator has bound its sending application and facility to
the submitting account (`hl7_sources.py`); that binding, not the message, chooses the identifier
namespace. While identifiers from earlier releases are unreconciled, a sender creates no patient
unless an operator has recorded why none of them belongs to its namespace's register. An interface can instead be given its own credential (see "Interface credentials" in
`interoperability.md`), which opens only `POST /hl7/interface/adt`. It reads no records, though its answers reveal whether
an MRN is known. Someone with the application database role could clear a revocation. Until
`require-credential` is set, account tokens are still accepted for it. Without a credential there is no interface authentication beyond the account's bearer token: whoever holds it
can submit as every sender bound to that account, so give each feed its own account. That account
needs `patients:write`, which also allows reading patients. Identifier reconciliation requires the
administrator role.

Limits: the application database role cannot change or delete reconciliation history, but it can
insert rows there, delete audit events, and change identifiers, interfaces and namespaces directly,
so source trust is only as strong as that credential. Operator changes are audited without a named
person. A user bound to an interface cannot be removed. Reconciliation history keeps the MRN and the
reason after the patient is deleted, with no automatic expiry: put no patient details in a reason. See
[interoperability.md](interoperability.md#patient-identity).

## Development and test safeguards

- **Disposable test databases.** Each test run creates its own PostgreSQL database with
  an ownership marker, verifies its identity before writing, empties it around every
  test and drops it when the run finishes normally. Databases left by interrupted runs
  are reported by later runs, not deleted automatically. Existing databases are never used.
- **Fail-closed configuration.** Tests read only `.env.test`, which must declare
  `MEDIBRIDGE_ENV=test`; the development `.env` is never loaded. Superuser test roles
  are refused unless explicitly allowed in `.env.test`, and runs that bypass the safety
  setup are rejected. Inherited `PGHOSTADDR`, `PGSERVICE` and `PGOPTIONS`, which libpq
  would apply despite the explicit settings, stop the run, and the harness checks the
  address its create, clean and drop connections actually reached before using them. CI uses a dedicated
  non-superuser role.
- **Dependency audits.** CI runs `pip-audit --strict` and `npm audit` on every pull request
  and push to `main`.

Details: [development-and-testing.md](development-and-testing.md). A passing test suite
and clean audits show that known checks pass; they do not show that the application is
secure.

## Browser access and response headers

- **Preferred path.** The Vite development server proxies `/api` to the backend, so the browser
  is same-origin and needs no CORS. Set `VITE_API_BASE_URL=/api` for this path.
- **Explicit cross-origin access.** `CORS_ALLOWED_ORIGINS` is a comma-separated list of exact
  origins (`scheme://host[:port]`). Unset in development and test, it allows
  `http://localhost:5173` and `http://127.0.0.1:5173`, the Vite default port. Unset in production,
  it allows no cross-origin access, and production never inherits the development origins.
- **Refused configuration.** Wildcards, paths, queries, fragments, credentials and malformed values
  stop startup with a fixed message that does not echo the value. Localhost origins are refused in
  production. Credentialed CORS is never enabled; the frontend sends bearer tokens with
  `credentials: 'omit'`.
- **Allowed requests.** Methods `DELETE, GET, OPTIONS, PATCH, POST, PUT`; request headers
  `Authorization` and `Content-Type`; exposed header `X-Total-Count`.
- **Response headers on every HTTP response.** `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`. Responses other than the HTML
  documentation also carry `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.
  Headers the application sets are kept, except as stated below.
- **Caching.** Token responses (`/auth/...`) and responses to authenticated requests always carry
  `Cache-Control: no-store`, replacing any directive the application set. Other responses keep
  the application's caching headers.
- **Documentation exclusion.** `/docs` and `/redoc` load scripts and styles from a CDN, so they
  get no CSP. `/openapi.json` is JSON without scripts and does get the API CSP. The exclusion is
  limited to these two paths and is not a general relaxation.
- **Unexpected errors.** A 500 from an allowed origin keeps the CORS headers and the sanitized
  body. The error boundary, its access event and the sanitized response are unchanged.
- **Not provided here.** HSTS and TLS are ingress responsibilities; HSTS is not sent by the
  application, which also serves plain HTTP in development. These headers do not replace
  authentication or authorization, and CORS does not restrict non-browser clients.

## Metrics route

`GET /metrics` has no authentication. It answers 404 unless `METRICS_ENABLED` is set, serves only
counts and timings with fixed labels, and is not forwarded by the web proxy. The Vite development
proxy does forward it. Keep the API on an internal network when it is on.

## Request body limits

Every request has a body limit, enforced on the bytes the application actually receives:

- **Default: 1 MiB** for every route without its own limit.
- **`POST /auth/login`: 16 KiB.** A login form is small.
- **`POST /hl7/adt` and `POST /hl7/interface/adt`: 1 MiB.**

A declared `Content-Length` above the limit is refused before the application runs, so no route
reads the body and nothing is changed. A chunked or undeclared body is counted as it arrives; the
first chunk that takes the total past the limit stops the application. Either way the client gets
one `413` response with the JSON body `{"detail":"Request body is too large."}` and the security
headers above. A malformed or conflicting `Content-Length` gets a `400`. A response the application
has already started is never replaced.

Because the declared-length check runs before routing, an oversized `POST /hl7/adt` gets `413`
before authentication. This reveals nothing protected, and no body is read or stored.

An unauthenticated chunked request over the limit can receive no readable response. Authentication
rejects it before the body is read, and the server closes the connection while the client is still
sending, which can reset the client. The application does not drain the body to guarantee delivery.
Clients should not assume a readable response for an oversized unauthenticated upload.

## Rate limiting

Requests are limited per client address in fixed 60-second windows:

- **General: 300 requests per minute** for every HTTP request.
- **Login: 10 requests per minute** for `POST /auth/login`, counted in addition to the general limit.
- Both limits are configurable with `RATE_LIMIT_GENERAL_PER_MINUTE` and `RATE_LIMIT_LOGIN_PER_MINUTE`.
  Each must be a whole number from 1 to 1000000; anything else stops startup with a fixed message.

A request over a limit gets `429 Too Many Requests` with a fixed JSON body and `Retry-After` in whole
seconds. It is not forwarded to the application: a refused login reads no body and checks no
credentials.

- **Bounded state.** The counters are in memory in one process and track at most 10,000 client keys.
  Expired windows are dropped first; when the table is full, the least recently active key is dropped.
  A refused request still refreshes its key's recency.
- **Client address.** The direct peer address is used. `X-Forwarded-For` is read only when the peer is
  listed in `TRUSTED_PROXY_IPS` (exact IP addresses or CIDR ranges, comma-separated; `/0`, IPv4
  ranges wider than `/8` and IPv6 ranges wider than `/32` are refused at startup). Then it is read from the right,
  skipping trusted proxies, to the first untrusted address. A malformed value falls back to the peer.
  Behind a proxy that is not listed, all clients share one bucket.
- **Limits of this control.** It is not distributed: each process has its own counters, so a
  multi-process deployment allows that many times the limit. It does not replace authentication,
  authorization, or account lockout, and it is not a defence against a determined distributed attacker.

## Runtime configuration

Configuration is checked when the application starts, and the process refuses to start on a violation.
Messages are fixed and never echo a configured value.

- **Signing key (`JWT_SECRET_KEY`).** At least 48 characters, and three exact checks: a value starting with
  `replace`, in any case, or containing a known default phrase (such as `changeme` or `your-secret`) is
  refused as a placeholder; a repeated pattern (a shorter block repeated, such as `abcdefghijkl` four times)
  is refused; and a key in which one character makes up half the key or more is refused. These checks do not
  estimate entropy, and the application cannot tell a weak key from a strong one by looking at it. Generate
  the key with a cryptographically secure random source, for example `openssl rand -hex 32`, which yields a
  64-character key that passes.
- **Token lifetime (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`).** A whole number from 1 to 1440; default 30.
- **Production (`MEDIBRIDGE_ENV=production`).** `TEST_DB_ALLOW_SUPERUSER` must not be set, and `DB_PASSWORD`
  must be non-empty. Production also requires the token settings above and refuses localhost CORS origins
  (see Browser access).
- **Test-only settings** are allowed only outside production.

These checks do not replace secret management. The key and database password still have to be kept out of
source control and provided by the deployment.

## Personal data in logs, errors, audit events and storage

Principle: the service does not write patient data, credentials or request content to its logs,
its error text or its audit details. This section records what each channel contains. It is
engineering documentation, not a compliance statement.

- **Access log** (`medibridge.access`, stdout): method, route template (the code template of the
  matched route, never the raw path or query string), status, outcome, whether the response
  completed, and duration. No client address, headers or bodies. Uvicorn's own access records,
  which carry the raw target and client address, are dropped.
- **Error log** (`medibridge.errors`): an error category, the validated SQLSTATE, the method, the
  route template and frame labels. Exception messages, values and request bodies are not logged.
- **Client error text**: fixed messages. Validation responses carry only location, message and
  type. An HL7 segment-name rejection is the fixed text `Invalid HL7 segment name.`: the rejected
  line is not echoed, because a malformed line can carry patient data.
- **Audit events** (`audit_logs`): user id, action, resource type and id, outcome and, for HL7
  writes only, the source and message type. No demographics or message content are stored in
  event details, and the API never returns details.
- **HL7 tracking** (`hl7_messages`) also holds `payload_sha256`, an unsalted SHA-256 of the message. It is derived
  from demographics, so someone who can read the table could test a guessed message against it. No API returns it,
  and because no row links to a patient it remains after the patient is deleted.
- **HL7 tracking** (`hl7_messages`): sending application and facility, message control id, message
  type, status and receipt time. The raw message is not stored there.
- **HL7 message store** (`hl7_inbound_messages`, `hl7_inbound_attempts`): metadata of authenticated
  deliveries, including refused ones; not the message. Sender fields and control ID are whatever the
  sender put there, so they can contain anything it chose. The digest has the same guessing risk as
  above. Admins read it (`integration:read`); reads are not audited. Removal is the audited
  `purge-messages` operator command; rejected and unresolved records are capped per account,
  processed ones are not. Intake is also rate limited per account.
- **HL7 payloads** (`hl7_inbound_payloads`): whole messages, so demographics, when
  [retention](interoperability.md#payload-retention) is on. Not encrypted by the application and not
  logged. The application database role can read them without leaving an audit event, as can a
  database administrator, and database backups contain them until the backups are deleted. Any
  encryption at rest is whatever the disk or database host provides; this project configures none.

**Audit retention.** The application does not delete audit events, and it enforces no retention
period. Rows persist until they are removed through database operations. An operator who needs a
retention period must set it and carry out the removal under their own procedure; the application
does not do this automatically. Removing a user keeps their events (`user_id` becomes NULL).

## Known limitations

These findings come from code review during development. The priorities are preliminary
engineering judgements, not the result of a formal security assessment.

| Finding | Preliminary priority |
|---|---|
| Failed write attempts (rejected, not found, duplicate or constraint-violating requests; HL7 control ID conflicts, identity refusals and held updates are the exceptions) leave no `audit_logs` row; they appear only in operational logs | Medium |
| Reads of patient data (REST and FHIR) are not audited | Medium |
| The application enforces no audit retention period; removal is an operator procedure (see Personal data in logs, errors, audit events and storage) | Low |
| Logins, successful and failed, are not audited; a database-backed failure record would add a write to every failed authentication request, so it is deferred | Medium |
| REST patient update records an event for every matched update, including one that changes nothing (existing behavior; provider, appointment and HL7 updates skip no-ops) | Low |
| Login is rate limited per client address (see Rate limiting and `docs/rate-limiting-design.md`), but there is no account lockout, and the limit is per process | Medium |
| No refresh tokens and no token revocation list; tokens stay valid until they expire, unless the account is deactivated | Low |
| No password-strength policy for created users | Low |
| Connections from `database.get_connection()`, now used only by `migrate.py` and tests, have no application-configured timeout (existing PostgreSQL server or session settings may still apply), so a migration run can hang if PostgreSQL is unreachable (the shared engine, used by every application request, has a connect timeout, a pool wait timeout and per-transaction statement and lock timeouts, but no network read timeout or keepalive, so a call can still hang if the server stops responding mid-query) | Low (reliability) |
| Outside the test suite, libpq environment variables such as `PGHOSTADDR`, `PGSERVICE` and `PGOPTIONS` still apply to the application's connections (the shared engine) and to `migrate.py`, `provision_user.py` and `seed_demo_data.py`; the process environment must be trusted | Low (operational) |
| Database error messages can contain data: the shared engine hides bound parameters from its errors and statement log, but not the SQL text or PostgreSQL's own messages (such as a duplicate key value); unhandled errors reach the server log | Low |
| `/ready` is public and reports only ready or unavailable (fixed bodies, no host, user or error text); it runs one read-only `SELECT 1`, one check at a time. It does not verify the schema revision, so a deployment must run the migration before routing traffic | Low (reliability) |
| No HTTPS in the development setup | Low (deployment) |
| Branch protection is not configured, so CI results are not required before merging | Low (process) |

Planned follow-up work is listed in the [roadmap](../README.md#roadmap).

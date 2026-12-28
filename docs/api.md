# API guide

How to authenticate and call the MediBridge API, with synthetic examples. The complete,
generated reference (every field and schema) is served by the running backend at
`/docs` (Swagger UI), `/redoc` and `/openapi.json`; this guide does not repeat it.

All examples use fictional data. Never send real patient information.

## Conventions

- Base URL in the examples: `http://localhost:8000`.
- Request and response bodies are JSON unless stated otherwise. Login uses an HTML form
  body; HL7 messages are plain text; FHIR endpoints are covered in
  [interoperability.md](interoperability.md).
- Errors use the `{"detail": ...}` shape. Request validation failures (non-FHIR) return
  `422` with `detail` as a list of at most 20 entries. Each entry has exactly three keys:
  `loc`, `msg` and `type`. `loc` is a list of at most three strings: the location category
  (`body`, `query` or `path`), then one name when it is declared by the route, and `?`
  for anything else (nested fields, dictionary keys, extra fields, array positions). `msg`
  is a fixed message for the error type, and `type` is the matching Pydantic error type
  or `value_error` with `Invalid value` when the type is not recognized. Submitted values,
  custom validator messages and `input` or `ctx` are never returned. FHIR endpoints return
  404 and 422 errors as FHIR `OperationOutcome` resources instead.
- Lists (`GET /patients`, `GET /providers`, `GET /appointments`) return every record when
  no query parameter is given. `GET /patients` and `GET /providers` also accept filters and
  paging, described under [Directory search](#directory-search).

## Operations and access

Public operations need no token. All others need `Authorization: Bearer <token>`. Missing,
invalid or expired tokens, and tokens of deactivated accounts, get `401` with
`WWW-Authenticate: Bearer`. A valid token whose role lacks the permission gets
`403 {"detail": "Insufficient permissions"}`. Authentication and authorization are
checked before the request body is validated.

| Method | Path | Access | Success |
|---|---|---|---|
| GET | `/` | Public | 200 |
| GET | `/health` | Public | 200 |
| GET | `/ready` | Public | 200 (503 when not ready) |
| POST | `/auth/login` | Public | 200 |
| GET | `/auth/me` | Any signed-in user | 200 |
| GET | `/auth/admin-check` | admin | 200 |
| GET | `/audit-logs` | `audit:read` (admin) | 200 |
| GET | `/patients`, `/patients/{patient_id}` | `patients:read` (admin, clinician, scheduler) | 200 |
| POST | `/patients` | `patients:write` (admin, clinician) | 201 |
| PUT | `/patients/{patient_id}` | `patients:write` | 200 |
| DELETE | `/patients/{patient_id}` | `patients:write` | 204 |
| GET | `/providers`, `/providers/{provider_id}` | `providers:read` (all four roles) | 200 |
| POST | `/providers` | `providers:write` (admin) | 201 |
| PUT | `/providers/{provider_id}` | `providers:write` | 200 |
| DELETE | `/providers/{provider_id}` | `providers:write` | 204 |
| GET | `/appointments`, `/appointments/{appointment_id}` | `appointments:read` (admin, clinician, scheduler) | 200 |
| POST | `/appointments` | `appointments:write` (admin, scheduler) | 201 |
| PUT | `/appointments/{appointment_id}` | `appointments:write` | 200 |
| PATCH | `/appointments/{appointment_id}/cancel` | `appointments:write` | 200 |
| POST | `/hl7/adt` | `patients:write` (admin, clinician) | 200 |
| POST | `/hl7/interface/adt` | interface credential only, no user token | 200 |
| GET | `/metrics` | none; 404 unless `METRICS_ENABLED`, not forwarded by the web proxy | 200 |
| GET | `/hl7/messages` | `integration:read` (admin) | 200 |
| GET | `/identity/namespaces` | `identity:manage` (admin) | 200 |
| GET | `/identity/unscoped-identifiers` | `identity:manage` (admin) | 200 |
| GET | `/identity/reconciliations` | `identity:manage` (admin) | 200 |
| POST | `/identity/identifiers/{identifier_id}/reconcile` | `identity:manage` (admin) | 200 |
| GET | `/fhir/metadata` | Public | 200 |
| GET | `/fhir/Patient`, `/fhir/Patient/{patient_id}` | `patients:read` | 200 |
| GET | `/fhir/Practitioner`, `/fhir/Practitioner/{practitioner_id}` | `providers:read` | 200 |
| GET | `/fhir/PractitionerRole`, `/fhir/PractitionerRole/{role_id}` | `providers:read` | 200 |
| GET | `/dashboard/summary`, `/dashboard/trends` | `dashboard:read` (admin, clinician) | 200 |

That is 32 operations. Permissions are defined in [permissions.py](../permissions.py); the
`users:manage` permission is defined but not used by any route.

## Examples

The commands are written for a POSIX shell (bash, zsh, or Git Bash on Windows) with
`curl` and the project's Python environment active. In Windows PowerShell, use
Swagger UI or adapt them: call `curl.exe` rather than `curl` (an alias of
`Invoke-WebRequest` in Windows PowerShell 5.1) and adjust quoting.

```bash
API=http://localhost:8000
```

Response bodies below are examples. Identifiers and timestamps will differ, and `…`
marks content left out for brevity. Identifiers can have gaps: a rejected insert (for
example a conflict) still uses up a sequence value.

These examples were run in order, unchanged, in Git Bash on Windows against the real
application and a fresh PostgreSQL 18 database on 2026-11-21, together with the error
cases described below.

### Health

```bash
curl -s "$API/health"
```

```json
{"status": "healthy", "service": "MediBridge API"}
```

This shows that the process is running. It does not check the database.

### Readiness

`GET /ready` is for a load balancer or orchestrator. Unlike `/health` (liveness: the process is
up, never touches the database) it runs one read-only `SELECT 1` through the shared pool.

| Case | Response |
|---|---|
| The database answers within 2 seconds | `200 {"status": "ready"}` |
| The check fails (unreachable, wrong credentials, exhausted pool) or does not finish in time | `503 {"status": "unavailable"}` |

The body is fixed: it never contains a host, port, user, database name or error text, and the
endpoint needs no token. At most one check runs at a time. A probe that arrives while one is running shares its
result, so overlapping health checkers all get the true answer; once that check has overrun its 2 second
deadline (a hung connect), further probes get `503` at once instead of queueing behind it. The statement
is read-only, writes no audit event and never runs or checks a migration. Route traffic by
`/ready`; restart by `/health`, because a database outage should take an instance out of
rotation, not kill it.

Readiness answers whether this instance can serve requests, not whether PostgreSQL is up. A held pool
(for example a lock pile-up that leaves no free connection) makes `/ready` return `503` while the database
is healthy, because requests that need the database would fail too. That is intended; see
[load-and-fault-testing.md](operations/load-and-fault-testing.md).

### Authentication

A token stays valid only until its expiry or the next change to its account's credentials
or active state (password rotation, deactivation, reactivation performed by the operator
command). After such a change the same token receives the generic 401.

`POST /auth/login` takes a **form-encoded** body (`application/x-www-form-urlencoded`)
with `username` and `password`, not JSON. The following prompts for the credentials,
sends the password through standard input (so it appears neither in the command line nor
in shell history), and keeps the token in a shell variable without printing it:

```bash
read -r -p "Username: " MB_USERNAME
read -r -s -p "Password: " MB_PASSWORD; echo
TOKEN=$(printf '%s' "$MB_PASSWORD" \
  | curl -s -X POST "$API/auth/login" \
      --data-urlencode "username=$MB_USERNAME" --data-urlencode "password@-" \
  | python -c "import json, sys; print(json.load(sys.stdin)['access_token'])")
unset MB_PASSWORD
AUTH="Authorization: Bearer $TOKEN"
```

A successful login returns:

```json
{"access_token": "…", "token_type": "bearer", "expires_in": 1800}
```

`expires_in` is in seconds (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES` × 60). There are no refresh
tokens; sign in again when the token expires. Wrong credentials and inactive accounts
both return `401 {"detail": "Incorrect username or password"}`, and the snippet above
then fails with a Python `KeyError` instead of setting `TOKEN`. Missing form fields
return `422`.

Check the token:

```bash
curl -s -H "$AUTH" "$API/auth/me"
```

```json
{"id": 1, "username": "demo.admin", "email": "demo.admin@example.org", "role": "admin", "is_active": true}
```

### Patients

Create a patient (requires `patients:write`) and keep its `id`:

```bash
PATIENT_ID=$(curl -s -X POST "$API/patients" -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"first_name": "Avery", "last_name": "Example", "date_of_birth": "1985-03-14", "gender": "female"}' \
  | python -c "import json, sys; print(json.load(sys.stdin)['id'])")
```

The response is `201`:

```json
{"id": 42, "first_name": "Avery", "last_name": "Example", "date_of_birth": "1985-03-14", "gender": "female"}
```

`first_name` and `last_name` are required (1–100 characters, not blank),
`date_of_birth` must not be in the future, and `gender` is one of `male`, `female`,
`other` or `unknown`; anything else returns `422`. The create is recorded in the audit
log in the same database transaction.

Read and list:

```bash
curl -s -H "$AUTH" "$API/patients/$PATIENT_ID"
curl -s -H "$AUTH" "$API/patients"
```

An unknown ID returns `404 {"detail": "Patient not found"}`. `PUT /patients/{patient_id}`
takes the same body as create; `DELETE` returns `204` with no body.

### Providers

Create a provider (admin only) and keep its `id`:

```bash
PROVIDER_ID=$(curl -s -X POST "$API/providers" -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"first_name": "Jordan", "last_name": "Sample", "specialty": "Cardiology", "email": "jordan.sample@example.org", "phone": "555-0100"}' \
  | python -c "import json, sys; print(json.load(sys.stdin)['id'])")
```

```json
{"first_name": "Jordan", "last_name": "Sample", "specialty": "Cardiology", "email": "jordan.sample@example.org", "phone": "555-0100", "id": 7, "created_at": "…"}
```

`email` and `phone` are optional; emails are stored in lower case and must be unique. A
duplicate email returns `409 {"detail": "A provider with this email already exists."}`.
`GET /providers` and `GET /providers/{provider_id}` are available to every role;
`PUT` and `DELETE` are admin-only.

### Directory search

`GET /patients` and `GET /providers` return every record, ordered by `id`, when no query
parameter is given, with no `X-Total-Count` header. When any parameter below is given, the
response is the filtered and/or paged list, with `X-Total-Count` set to the number of records
that match the filters before paging. The body holds the page; the item fields are the same
as in the unfiltered list.

| Endpoint | Filter parameters | Paging parameters |
|---|---|---|
| `GET /patients` | `family`, `given`, `identifier` | `limit`, `offset` |
| `GET /providers` | `name`, `specialty` | `limit`, `offset` |

Matching rules:

- `family` (patients) and `given` (patients) match the start of the last name and of the
  first name, ignoring case.
- `name` (providers) matches a provider whose first name or last name starts with the value,
  ignoring case. It does not match a full name such as `Jane Smith`.
- `specialty` (providers) matches the start of the specialty, ignoring case.
- `identifier` (patients) matches a patient that has an identifier with exactly this value.
  `system|value` also requires the identifier's system to be exactly `system`. The value is
  split at the first `|`, so `urn:pipe|a|b` means system `urn:pipe` and value `a|b`. A patient
  with several matching identifiers is returned once.
- Several filters combine with AND.
- Matching is prefix-only, with no infix or fuzzy matching. `%`, `_` and `\` in a value match
  literally. Values are used exactly as sent: nothing is trimmed or normalized.
- Empty values differ by filter kind. An empty prefix value (`family=`, `given=`, `name=`,
  `specialty=`) is a prefix of every value, so it matches every record that has that field.
  An empty `identifier` is an exact match: `identifier=` and `identifier=system|` match only
  an identifier whose value is empty, so they return no patients in normal data.
- The patient list never returns identifiers or MRNs. The `identifier` filter matches them
  without returning them.

Paging:

- `limit` is an integer from 1 to 100.
- `offset` is an integer from 0 to 9223372036854775807.
- With `limit` alone, the offset is 0. With `offset` alone, the page size is 25. With neither
  (a filtered request with no `limit` or `offset`), every matching row is returned in one
  list. A request with no parameters at all is the unfiltered list, with no header.
- Pages follow id order. An `offset` past the last match returns `[]` with the total still set.
- Invalid values (for example `limit=0`, `limit=101`, `offset=-1`, or a non-integer) return
  `422` with the usual validation detail.

```bash
curl -s -i -H "$AUTH" "$API/patients?family=smi&limit=2&offset=2" | grep -i "^x-total-count"
curl -s -H "$AUTH" "$API/providers?specialty=card"
```

The page and the total come from two statements in one read-only READ COMMITTED transaction.
Each statement sees the data committed when it starts, so a patient or provider created or
deleted between the two can make `X-Total-Count` disagree with the page; there is no cursor.
Access rules are the same as for the unfiltered lists. The application does not configure CORS.
A browser on another origin can read `X-Total-Count` only if the deployment's CORS settings
expose that header.

### Appointments

Schedule an appointment for the patient and provider created above (admin or scheduler).
Timestamps must include a UTC offset, and `ends_at` must be after `starts_at`:

```bash
APPOINTMENT_ID=$(curl -s -X POST "$API/appointments" -H "$AUTH" -H "Content-Type: application/json" \
  -d "{\"patient_id\": $PATIENT_ID, \"provider_id\": $PROVIDER_ID, \"starts_at\": \"2031-01-06T09:00:00-06:00\", \"ends_at\": \"2031-01-06T09:30:00-06:00\", \"reason\": \"Synthetic follow-up visit\"}" \
  | python -c "import json, sys; print(json.load(sys.stdin)['id'])")
```

```json
{"patient_id": 42, "provider_id": 7, "starts_at": "…", "ends_at": "…", "reason": "Synthetic follow-up visit", "id": 3, "status": "scheduled", "created_at": "…", "version": 1}
```

`starts_at` and `ends_at` come back as the same instants that were sent, written in UTC with a
trailing `Z` (for example a request for `2031-03-09T01:30:00-06:00` returns
`2031-03-09T07:30:00Z`). The offset of the request is not kept; the instant is. See
"Timestamps" below.

| Case | Response |
|---|---|
| No UTC offset, or `ends_at` not after `starts_at` | `422` |
| Unknown `patient_id` or `provider_id` | `404 {"detail": "Patient not found"}` or `"Provider not found"` |
| Overlaps another **scheduled** appointment of the same provider | `409 {"detail": "This provider already has a scheduled appointment during the requested time."}` |

Back-to-back appointments (one ending exactly when the next starts) are allowed, and
cancelled or completed appointments do not block a time slot.

List with optional filters, then cancel:

```bash
curl -s -H "$AUTH" "$API/appointments?provider_id=$PROVIDER_ID&status=scheduled"
# The version comes from the appointment you read (its "version" field).
curl -s -X PATCH -H "$AUTH" -H "Content-Type: application/json" -d '{"version": 1}'   "$API/appointments/$APPOINTMENT_ID/cancel"
```

Cancelling returns the appointment with `"status": "cancelled"`; an unknown ID returns
`404 {"detail": "Appointment not found"}`. `PUT /appointments/{appointment_id}` replaces
`starts_at`, `ends_at`, `status` (`scheduled`, `completed` or `cancelled`) and `reason`, and
requires the `version` the client last read.

#### Versions, status transitions and conflicts

Every appointment carries an integer `version`. It is 1 when the appointment is created and
grows by one with each write that changes it. It appears in every appointment response and
in each item of the list.

- `PUT /appointments/{id}` **requires** `version` in the body (`422` without it, or if it is
  not an integer from 1 to 2147483647). The server compares it with the stored version under
  the row lock, in the write's own transaction, so two writers that read the same version can
  never both succeed: one gets `409`, and a stale form can never overwrite newer state.
- `PATCH /appointments/{id}/cancel` **requires** the body `{"version": N}`, enforced exactly like
  PUT's (`422` without it, `409` if it is stale). A cancellation therefore never applies to a state the caller did not
  see. Repeating the call on an already cancelled appointment is still idempotent, whatever version is sent.
- Supported status transitions are `scheduled -> scheduled` (change times or reason),
  `scheduled -> completed` and `scheduled -> cancelled`. `completed` and `cancelled` are
  terminal: they cannot be rescheduled, revived or switched to the other terminal status.
- Repeats are idempotent. Cancelling a cancelled appointment, or sending a PUT whose fields
  all equal the stored ones, returns the stored appointment: no change, no version bump, no
  audit event.
- A refused write changes nothing, bumps nothing and records no audit event.

| Case | Response |
|---|---|
| Stale `version` (the appointment changed since it was read) | `409 {"detail": "…", "code": "appointment_version_conflict"}` |
| The appointment is completed or cancelled and the request would change it (a reschedule, a revival, cancelling a completed appointment) | `409 {"detail": "…", "code": "appointment_state_conflict"}` |
| The new times overlap another scheduled appointment of the provider | `409 {"detail": "This provider already has a scheduled appointment during the requested time."}` (no `code`, unchanged) |
| Unknown appointment | `404 {"detail": "Appointment not found"}` |

`detail` is always a string. A client should reload the appointment (`GET`) after either coded
`409` and let the user review it; it must not resend the write automatically.

**Compatibility.** Appointment responses gain a trailing `version` field (additive). `PUT`
without `version` is now `422`, and a `PUT` or cancellation that revives or alters a
completed or cancelled appointment is now `409` (it used to succeed, or fail only on the
overlap rule). The shipped frontend is updated in the same change. Cancelling a completed
appointment used to be accepted and is now refused.

#### Schedule views

`GET /appointments` also accepts the schedule parameters below. A request that uses none of
them is unchanged: every appointment, with no `X-Total-Count` header.

| Parameter | Meaning |
|---|---|
| `starts_from` | Inclusive lower bound on `starts_at`. Timezone-aware, for example `2031-05-01T10:00:00Z` or `2031-05-01T12:00:00+02:00`. |
| `starts_before` | Exclusive upper bound on `starts_at`. Timezone-aware, as above. |
| `limit` | Page size, 1–100. |
| `offset` | Records to skip, 0 up to the PostgreSQL bigint maximum (9223372036854775807). `offset` alone uses a page of 25. |
| `sort` | Only `starts_at`, which is the default order. Any other value returns `422`. |
| `include_details` | `true` adds `patient_name`, `provider_name` and `provider_specialty` to each item. |

- Both bounds are compared as instants. An empty range (`starts_before` not later than `starts_from`) or an inverted one returns `422`. Either bound may be given alone; a datetime without a UTC offset returns `422`.
- The existing `patient_id`, `provider_id` and `status` filters combine with the new parameters using AND.
- Order is always `starts_at`, then `id`, so records with equal start times keep a stable position across pages.
- `include_details=true` requires `appointments:read`, `patients:read` and `providers:read`. A role without the patient or provider read permission gets `403 {"detail": "Insufficient permissions"}`; no token gets `401`. The expanded fields are never returned without that check.
- No patient MRN is returned by any list response.
- The three display fields are absent unless `include_details=true` is sent. In the OpenAPI schema the list items are `AppointmentListItem`: the appointment object plus those optional fields. Generated clients may represent them as nullable; they should treat them as absent when details are not requested.
- A request using any schedule parameter returns `X-Total-Count`: the number of matching appointments across all pages, not the length of the page. Requests that use only `patient_id`, `provider_id` or `status` keep their previous response and send no header.
- An unpaginated schedule request returns every match, and `X-Total-Count` is the length of that complete result.
- A paginated request runs the page query and the count as two statements in one read-only READ COMMITTED transaction. Each statement sees the data committed when it starts, so a write committed between them can make the total differ from the rows on the page.

### Temporary database unavailability

When the database cannot be reached or the connection pool is exhausted, a request fails with
`503 {"detail": "Service temporarily unavailable"}` and a `Retry-After` header (5 seconds for an
exhausted pool, 10 for an unreachable database; they are hints, not a schedule). Under `/fhir/` the body is
an `OperationOutcome` with issue code `transient`. The body never names a host, user, database or error text.

Only established connectivity failures qualify: a pool timeout, a failed connect, a connection that the server
or network dropped before the commit, and the server's own "shutting down", "not accepting connections yet"
and "too many connections" states. A `503` means the request had no effect, so it is safe to repeat; the API
does not retry anything itself.

Everything else keeps its previous behaviour: constraint violations stay `409` or `404` as documented, and
statement timeouts, lock timeouts, deadlocks and unexpected database errors stay a generic `500`. A connection
lost **during the commit** also stays `500` with no `Retry-After`: PostgreSQL may or may not have applied the
transaction, so the API does not tell the client that repeating it is safe. Check the record before retrying
such a write. `/health` and `/ready` are unchanged.

### Database integrity conflicts

Deleting a patient or provider who still has appointments is refused by the database:

```bash
curl -s -o /dev/null -w "%{http_code}\n" -X DELETE -H "$AUTH" "$API/patients/$PATIENT_ID"
```

returns `409` with `{"detail": "Patient has appointments and cannot be deleted."}`
(for providers: `"Provider has appointments and cannot be deleted."`). Cancelled
appointments still count; deleting a patient also deletes the patient's identifiers.

### Authentication and authorization failures

| Request | Response |
|---|---|
| No `Authorization` header, or an invalid or expired token | `401 {"detail": "Invalid or missing authentication credentials"}`, header `WWW-Authenticate: Bearer` |
| Valid token, insufficient role (for example a `viewer` calling `GET /patients`) | `403 {"detail": "Insufficient permissions"}` |

### HL7 ADT intake

`POST /hl7/adt` accepts one HL7 v2 message as `text/plain`, from a sender
[configured for the signed-in account](interoperability.md#patient-identity). Save a synthetic message
such as the `ADT^A04` example in
[interoperability.md](interoperability.md#example-adta04-registration) as `adt-a04.hl7`, then:

```bash
curl -s -X POST "$API/hl7/adt" -H "$AUTH" -H "Content-Type: text/plain" --data-binary @adt-a04.hl7
```

```json
{"status": "created", "patient_id": 43, "mrn": "SYN-000123"}
```

Use `--data-binary`: `-d` would strip the line breaks between segments. To receive an HL7
acknowledgment instead of JSON, add `-H "Accept: application/hl7-v2"`. Other content
types return `415`. Statuses, ACK codes and duplicate handling are described in
[interoperability.md](interoperability.md#hl7-v2-adt-intake).

### FHIR

```bash
curl -s "$API/fhir/metadata"
curl -s -H "$AUTH" "$API/fhir/Patient?family=Exam&_count=10"
curl -s -H "$AUTH" "$API/fhir/Practitioner/$PROVIDER_ID"
```

Search parameters, paging, content types and error formats are described in
[interoperability.md](interoperability.md#fhir-r4).

### Dashboard

```bash
curl -s -H "$AUTH" "$API/dashboard/summary"
curl -s -H "$AUTH" "$API/dashboard/trends?from=2026-06-01&to=2026-06-30"
```

Aggregate counts only; no response contains patient identifiers or any row-level data.
Both routes need `dashboard:read` (admin and clinician; scheduler and viewer get `403`,
a missing token `401`). Each section is also gated by its own permission, decided once
per request, and the database is not queried for a section the caller cannot see. An
unauthorized section is absent from the JSON, never zero-filled: `patients`
(`patients:read`), `providers` (`providers:read`), `appointments` (`appointments:read`)
and `hl7` (`integration:read`, admin only). An admin sees all four sections, a clinician
the first three.

`as_of` is captured once per request, in UTC with microseconds and a `Z` suffix, and
every window below is derived from it. "Today" is the half-open UTC day
`[midnight, next midnight)`; "upcoming" is `[as_of, as_of + 168 hours)`.

`GET /dashboard/summary` returns:

- `patients`: `total`; `by_gender` (`male`, `female`, `other`, `unknown`, and
  `unrecognized` for any other stored value); `age_bands` (`0-17`, `18-39`, `40-64`,
  `65+`, `invalid_dob`). Age is completed years at the `as_of` UTC date (a Feb 29 birthday
  is reached on Mar 1 in non-leap years); a date of birth after that date is
  `invalid_dob`. Each distribution sums to `total`.
- `providers`: `total`.
- `appointments`: `today` (`scheduled`, `completed`, `cancelled`, by start time),
  `upcoming_scheduled_7_days` (status `scheduled`, start in the upcoming window) and
  `by_status` (all time).
- `hl7`: `processed_today` and `processed_total` (status `processed` only) and
  `by_message_type` (all time: `ADT^A04`, `ADT^A08`, and `unrecognized` for any other
  stored type). Rejections, failures, duplicates and registrations are not reported.

`GET /dashboard/trends` takes `from` and `to`, each a strict UTC date `YYYY-MM-DD`; both
or neither (neither means the 30 inclusive days ending today). `422` when only one is
given, a date is malformed, `from` is after `to`, `to` is after today (UTC), or the
window exceeds 90 days. The response has `as_of`, `window` (`from`, `to`, `days`,
`timezone: "UTC"`) and, per visible section, a `series` with one entry for every date of
the window in ascending order, zero-filled: `appointments` (`scheduled`, `completed`,
`cancelled` by current status, grouped by start date; not status transitions),
`providers` (`created`, by creation date) and `hl7` (`processed`, by receipt date).
Patient creation trends are not provided. Day boundaries are half-open UTC.

Limitations. A request runs in one read-only transaction at READ COMMITTED, so each
statement sees the data committed when it starts; sections and series are not one
snapshot, and counts may differ slightly under concurrent writes. Small-cell suppression
is not applied because the data is synthetic; any use with real data requires that to be
reassessed first.

### Audit log

```bash
curl -s -H "$AUTH" "$API/audit-logs?limit=20&offset=0"
```

Admin only. Returns `{"limit": 20, "offset": 0, "items": [...]}`, newest first (created
time, then id). `limit` is 1–100 (default 50); `offset` is 0 to 9223372036854775807 (the
PostgreSQL bigint maximum, so a huge offset is a `422`, not a server error). Each item has
exactly `id`, `user_id`, `action`, `resource_type`, `resource_id`, `outcome` and
`created_at` (ISO 8601 in UTC, trailing `Z`); the `details` column is never returned, and there is
no total count.

Optional filters, all exact (case-sensitive) matches combined with AND: `action`,
`resource_type`, `resource_id` (1–100 characters each), `outcome` (`success` or
`failure`), `user_id` (integer 1–2147483647), and `created_from` / `created_to`
(timezone-aware ISO 8601, converted to UTC; `created_from` inclusive, `created_to`
exclusive). Naive, malformed, equal or inverted bounds and out-of-range values return
`422`; the error text never contains stored data. Filter values are bound parameters.

Successful REST patient, provider and appointment writes, and successful HL7 patient
registrations and updates, write audit events, as does a reused HL7 control ID with different
content (`hl7.control_id_conflict`), as do identity refusals and held updates (`hl7.update_held`). Other failed, duplicate and no-op requests write none, and logins and reads are not audited. See
[security.md](security.md#known-limitations).

### HL7 messages

```bash
curl -s -H "$AUTH" "$API/hl7/messages?message_type=ADT%5EA04&limit=20"
```

Admin only (`integration:read`); other roles get `403`, unauthenticated callers `401`.
Returns `{"limit", "offset", "items"}`, newest first (`received_at`, then `id`, so paging is
stable when timestamps tie). `limit` is 1–100 (default 50); `offset` is 0 to
9223372036854775807. Each item has exactly `id`, `sending_application`,
`sending_facility`, `message_type`, `status` and `received_at` (ISO 8601 in UTC, trailing
`Z`). The message control ID, the
raw message and patient identifiers are never returned. The sender fields are externally
supplied metadata, shown only to admins.

Optional filters, exact and AND-combined: `sending_application` and `sending_facility`
(1–100 characters; an API policy, not a database constraint, since the columns are
unbounded text), `message_type` (exactly `ADT^A04` or `ADT^A08`), and `received_from` /
`received_to` (timezone-aware ISO 8601, converted to UTC; `received_from` inclusive,
`received_to` exclusive). There is no status or control-ID filter; unknown query
parameters are ignored. Malformed, naive, equal or inverted bounds and out-of-range values
return `422`.


`POST /hl7/interface/adt` is the same intake for an [interface credential](interoperability.md#interface-credentials).

Messages received, including refused ones, are a separate list: `GET /hl7/inbound`
(`limit`, `offset`, `status`) and `GET /hl7/inbound/{id}`, both admin only. See
[Message store](interoperability.md#message-store).

## Frontend API readiness

Status as inspected in `frontend/src` at the synchronized main. The frontend uses demo data
unless `VITE_DATA_SOURCE=api` is set, and then only for the features marked live. Sign-in
calls the backend in both modes. Nothing here describes a production-ready integration.

| Feature | Endpoints | Permission | Paging and filters | Ordering | Frontend status |
|---|---|---|---|---|---|
| Patient directory | `GET /patients` | `patients:read` (admin, clinician, scheduler) | `family`, `given`, `identifier`, `limit` 1-100, `offset`; `X-Total-Count` when filtered or paged | id | Live with `VITE_DATA_SOURCE=api`: the Patients page searches and pages on the server (`api/directory.ts`) |
| Provider directory | `GET /providers`, `GET /providers/{id}` | `providers:read` (all roles) | `name`, `specialty`, `limit`, `offset`, `X-Total-Count` when filtered or paged | id | Live with `VITE_DATA_SOURCE=api` (`services/providers.ts`) |
| Appointment schedule | `GET /appointments`, `GET /appointments/{id}` | `appointments:read` | `patient_id`, `provider_id`, `status`, `starts_from`, `starts_before`, `limit`, `offset` | starts_at, id | Live with `VITE_DATA_SOURCE=api`: the Appointments page lists, filters and pages on the server and books, reschedules and cancels for admin and scheduler (`api/appointments.ts`) |
| Dashboard overview | `GET /dashboard/summary` | `dashboard:read` plus domain reads | none | not applicable | Live on the Dashboard page with `VITE_DATA_SOURCE=api` (`api/dashboard.ts`), for admin and clinician |
| Dashboard trends | `GET /dashboard/trends` | `dashboard:read` plus domain reads | `from`, `to` (UTC dates, 90-day maximum, 30-day default) | ascending dates, zero-filled | Live on the Dashboard page with `VITE_DATA_SOURCE=api` (`api/dashboard.ts`): 7, 30, 90 days or a custom range; demo charts use `services/dashboardTrends.ts` |
| HL7 activity | `GET /hl7/messages` | `integration:read` (admin) | `limit`, `offset`, sender filters, `message_type`, `received_from`, `received_to` | received_at DESC, id DESC | Live with `VITE_DATA_SOURCE=api` for administrators: the HL7 Integration page shows message-processing metadata (`api/activity.ts`); message content is never requested |
| Audit log | `GET /audit-logs` | `audit:read` (admin) | `limit`, `offset`, `action`, `resource_type`, `resource_id`, `outcome`, `user_id`, `created_from`, `created_to` | created_at DESC, id DESC | Live with `VITE_DATA_SOURCE=api` for administrators: the Audit Logs page filters and pages on the server (`api/activity.ts`) |
| FHIR explorer | `GET /fhir/metadata`, `GET /fhir/Patient`, `/fhir/Practitioner`, `/fhir/PractitionerRole` | Bearer token except `/fhir/metadata` | `_count`, `_offset` | bundle order | Typed client `api/fhir.ts` (navigation links followed only on the API's own origin); the FHIR Explorer searches and reads these resources, within the types the role may read |
| Sign-in | `POST /auth/login`, `GET /auth/me` | none, then Bearer token | not applicable | not applicable | Connected (`services/auth.ts`) |

Empty results: list endpoints return `[]`, and filtered or paged calls report `X-Total-Count: 0`.
Errors: 401 for missing or invalid tokens, 403 for missing permissions, 404 for unknown
identifiers, and 422 for invalid parameters, using FastAPI's `detail` format.
Freshness: each request reads committed data. Dashboard sections are separate statements
under READ COMMITTED, so they are not one point-in-time snapshot.
Security: HL7 sender metadata and filter values may be sensitive. Query strings and 422
bodies may echo filter values. Access logs are not sanitized by this application.

## Timestamps

Every instant the API returns (appointment `starts_at`, `ends_at` and `created_at`, provider
`created_at`, audit `created_at`, HL7 activity `received_at`) is written in UTC with a trailing
`Z`, for example `2031-03-09T07:30:00Z`, whatever time zone the database session runs in and
whatever the date (daylight saving included). Previously these fields carried the database
session's offset (for example `-06:00` or `-05:00`); the instant is unchanged, so a client that
parses ISO 8601 needs no change, and one that compared the text must now expect `Z`. The
dashboard already used UTC. FHIR resources carry no instants.

Requests are unchanged: appointment times and the `starts_from`/`starts_before` filters accept
any UTC offset and are compared as instants; a value without an offset is `422`. Appointment
times are validated as instants too, so an appointment that crosses the autumn clock change
(01:30 CDT to 01:00 CST) is valid and reads back correctly. The database session time zone is
not changed. A client that shows local times should format the instant in the viewer's zone,
using the offset in force on that date; the web client does so.

# MediBridge Healthcare Platform — Dashboard

React dashboard for the MediBridge Healthcare Platform. It runs on synthetic
demo data by default, and the **Dashboard**, **Patients** and **Providers**
pages can optionally read live data from the MediBridge FastAPI backend.

**Stack:** React 19 · TypeScript · Vite 8 · Tailwind CSS v4 · Vitest

> All demo records are synthetic. No real patient information is included in
> this repository.

## Quick start

Requires Node.js 26 (see `.nvmrc`; CI uses the same version).

```bash
cd frontend
npm ci
npm run dev
```

`npm ci` installs the exact versions in `package-lock.json`, as CI does.

Open the URL Vite prints (usually http://localhost:5173). The app starts in
**demo mode**, so no backend is needed.

| Command | Purpose |
|---|---|
| `npm run dev` | Start the development server with hot reload |
| `npm run build` | Type-check and build for production into `dist/` |
| `npm run preview` | Serve the production build locally |
| `npm run lint` | Run ESLint |
| `npm test` | Run the automated tests once |
| `npm run test:watch` | Run tests in watch mode |

## Data modes

The data source is chosen at build/start time with `VITE_DATA_SOURCE`.

| Mode | Value | Data pages | Settings |
|---|---|---|---|
| Demo (default) | `demo` or unset | Synthetic records, examples and notices; no network access | Saved in the browser |
| API | `api` | Live data on the Dashboard, Patients, Providers, Appointments, FHIR Explorer, HL7 Integration and Audit Logs pages (sign-in required; what each page offers follows the signed-in role, see "What uses real data" below); API health is checked without sign-in | Saved in the browser |

Any value other than `api` falls back to demo mode. The top bar always shows
which mode is active.

The mode is fixed when the app is built. An API-mode build does not contain
the synthetic datasets at all: they are loaded on demand only in demo builds
(`src/data/demo/load.ts`), and `build-separation.test.ts` builds both modes
and checks the output.

### Demo mode

Nothing to configure — just run `npm run dev`. Under **Settings → Demo
environment** you can add simulated latency or force request failures to
review loading, error and retry states. These settings are stored in your
browser only.

### API mode

1. Start the FastAPI backend on port 8000 (see [Running the backend](#running-the-backend)).
2. Create `frontend/.env.local` (git-ignored). See `.env.example` for all options:

   ```bash
   VITE_DATA_SOURCE=api
   VITE_API_BASE_URL=/api
   ```

3. Restart `npm run dev`. Environment variables and `vite.config.ts` are only
   read when the server starts.
4. Open **Patients** and sign in with a MediBridge account. For an admin or
   clinician the Dashboard then shows the live summary and trends as well.

#### Running the backend

Setting up the backend (Python 3.14, PostgreSQL, `.env`, migrations and a
first user account) is described in
[docs/getting-started.md](../docs/getting-started.md). There is no sign-up
endpoint; that guide shows the temporary procedure for creating accounts. Use
the role `admin`, `clinician` or `scheduler` to be able to view patients; every
role can view providers.

#### Configuration reference

| Variable | Default | Exposed to browser | Description |
|---|---|---|---|
| `VITE_DATA_SOURCE` | `demo` | Yes | `demo` or `api` |
| `VITE_API_BASE_URL` | `http://localhost:8000` | Yes | Base URL for API requests. Use `/api` to go through the Vite proxy |
| `API_PROXY_TARGET` | `http://localhost:8000` | No | Where the `/api` proxy forwards requests |

Never put passwords, tokens or other secrets in `VITE_*` variables: they are
compiled into the JavaScript bundle.

#### Vite proxy and CORS

The simplest local setup is same-origin: the dev server and `npm run preview`
proxy `/api/*` to the backend, so the browser never makes a cross-origin
request:

```
browser → http://localhost:5173/api/patients → http://localhost:8000/patients
```

Set `VITE_API_BASE_URL=/api` to use it, and `API_PROXY_TARGET` if the backend
is not on port 8000. The proxy exists only in Vite's dev and preview servers.

To call the backend directly (for example `VITE_API_BASE_URL=http://localhost:8000`),
the backend's `CORS_ALLOWED_ORIGINS` must list the dashboard's exact origin. In
development and test, when it is unset, the backend allows `http://localhost:5173`
and `http://127.0.0.1:5173`; in production, when it is unset, it allows no
cross-origin access, and localhost origins are refused. Credentials (cookies) are
never sent. Details: [docs/security.md](../docs/security.md).

A production deployment needs either a reverse proxy that serves the dashboard
and API from the same origin, or `CORS_ALLOWED_ORIGINS` set to the dashboard's
origin.

#### Content-Security-Policy

`npm run preview` serves the production build with a Content-Security-Policy
(`preview-csp.ts`) so the build can be checked locally under a strict policy:
scripts, styles, fonts and images from the page's own origin only (images also
as `data:` URLs), API connections to the page's origin or, when
`VITE_API_BASE_URL` is an absolute URL, to that origin only, no plugins, no
framing. The build needs no `'unsafe-inline'` or `'unsafe-eval'`.

The development server (`npm run dev`) sends no CSP, because Vite's hot module
replacement needs inline scripts and a WebSocket.

This header is not a production setting. The host that serves the built
dashboard must send its own Content-Security-Policy (at least as strict as the
preview policy, with `connect-src` naming the real API origin) and its own
security headers (`X-Content-Type-Options: nosniff`, `Referrer-Policy`,
`frame-ancestors` or `X-Frame-Options`, and HTTPS with HSTS).

## Authentication

API mode uses the backend's existing security model. Nothing is bypassed and
no credentials are stored in the code.

- **Sign-in:** opening any page that needs an account while signed out shows
  the sign-in form in place of the page; the address stays the same, and the
  page opens after signing in. The form posts username and password to
  `POST /auth/login` and receives a short-lived JWT. `GET /auth/me` is then
  used to show the user's name and role.
- **Requests:** the token is sent as `Authorization: Bearer …`. Cookies are not used.
  Every authenticated request goes through `services/authorizedRequest.ts`.
- **Authorization:** enforced by the backend on every request. The dashboard
  mirrors the backend role permissions (`src/auth/permissions.ts`) only to
  decide what to show: navigation lists the pages the user's role may open, and
  a page the role may not open is never mounted, so it makes no request; a direct
  visit shows an "access denied" message. An unknown role, or a profile that
  could not be loaded, gets no protected page. A test fails if the mirror and
  the backend's `permissions.py` differ. The backend's own 403 is still handled.
- **Token storage:** in memory only, never in localStorage, sessionStorage or
  cookies. Reloading the page or signing out discards it.
- **Session end:** the session ends when the user signs out, when the token
  expires (even if the page is idle), or when the server rejects the token
  (401). Each page is then removed, with the patient data it showed, and the
  sign-in form appears. A 401 ends only the session that sent the request,
  compared by session rather than by token (two quick sign-ins can receive the
  same token): a late 401 from an earlier session never signs out a newer one,
  and several 401s at once end the session once. A response that arrives after
  its session ended, including one still being read, is discarded. A failed
  sign-in ends nothing, and a 403 never ends a session.
- **Signing out is local.** The backend has no logout or revocation endpoint, so
  the token stays valid at the server until it expires (30 minutes by default),
  unless the account is deactivated or its password changes. There are no
  refresh tokens, so re-authentication is expected.

## What uses real data

| Area | Demo mode | API mode |
|---|---|---|
| Dashboard | Synthetic: summary cards, charts, schedule, activity | **Live API** for admin and clinician: summary counts and daily trends for the sections the role may see, and API health. Other roles see an explanation and API health only |
| Patients | Synthetic, read-only | **Live API**: server-side search and paging, profile, registration and editing (admin, clinician). Name, date of birth, gender and patient ID only |
| Providers | Synthetic | **Live API**: name, specialty, email, phone, created date |
| Appointments | Synthetic, read-only | **Live API**: server-filtered, paged schedule (list and calendar); booking, rescheduling and cancelling for admin and scheduler; clinicians read only |
| FHIR Explorer | Static examples with a demo-mode notice | **Live API**: read-only search and read of Patient, Practitioner and PractitionerRole, and the server's capability statement |
| HL7 Integration | A static sample with a demo-mode notice | **Live API** (administrators): message-processing metadata, newest first. Static pipeline and sample message stay, labelled as examples |
| Audit Logs | A demo-mode notice with an empty table; nothing is fabricated | **Live API** for administrators: audit events with server-side filters and previous/next paging |
| Settings | Saved in the browser only | Saved in the browser only |

A failed API request is always shown as an error with a retry button. Demo
records are never substituted for live data, and an API-mode build has none
to substitute.

The backend patient endpoint returns only `id`, `first_name`, `last_name`,
`date_of_birth` and `gender`. In API mode the dashboard does **not** invent
the other fields shown in demo mode (MRN, contact details, care status,
primary provider, last visit, registration source). Those columns and the
status filter are hidden, and a notice explains why.

API responses are validated before display. A response that is not a list, or
that contains a malformed record (for example an impossible date of birth such
as `1990-02-30`), is rejected as a whole and shown as an error rather than
partially displayed.

## Patients

In API mode the Patients page works on the server and never downloads the
whole directory:

- **Search:** last name and first name are case-insensitive prefix matches
  (`family`, `given`); an identifier must match exactly, optionally as
  `system|value`. Typing searches after a short pause and Enter searches at
  once. A newer search cancels the older one, so a late response never
  replaces the current results.
- **Paging:** 25 patients per page with `limit`/`offset`; the total is the
  backend's `X-Total-Count`. If the total shrinks below the current page,
  the last page is shown.
- **Profile:** opening a patient loads `GET /patients/{id}` in a side panel,
  so it shows the stored record, or says that it no longer exists.
- **Registration and editing** (`POST /patients`, `PUT /patients/{id}`) are
  shown only to roles with `patients:write` (admin, clinician). A scheduler
  can search and view; a viewer is told the page needs another role and no
  patient request is made. Fields are checked in the browser first (names of
  1-100 characters, a real date of birth not in the future, a gender); a failed
  submit focuses an error summary that links to each field. Saving sends one
  request at a time, and closing with unsaved changes asks first.
- The backend does not version patient records, so saving an edit replaces
  the stored record (the form says so). Deleting patients has no screen.

Demo mode keeps the synthetic, read-only registry with its extra demo
columns.

## Appointments

In API mode the Appointments page shows the real schedule from `GET /appointments`
(admin, clinician and scheduler; any other role sees an access-denied state and no
request is made). Demo mode keeps its synthetic calendar and list unchanged.

- **List and calendar over one set of filters.** Status, provider and patient (chosen by
  searching the directory on the server) filter both views; the list adds a date range.
  The list is paged on the server (25 a page, total from `X-Total-Count`, names from
  `include_details`). The calendar loads only the range it shows (a month grid, week or
  day, converted to timezone-aware `starts_from` / `starts_before`), 100 at a time, at most
  10 requests; if a period holds more it says "Showing the first N of T appointments in
  this period". The unpaged list is never requested.
- **Time zone.** Times are shown in the browser's zone, which is named in the list and
  calendar. Every timestamp is sent as an ISO instant with an offset. A local time that the
  clocks skip (spring change) is refused; a time that occurs twice (autumn change) uses the
  earlier occurrence and the confirmation says which offset applies.
- **Availability.** The backend has no availability data, so empty space in the calendar
  never means a provider is free, and the calendar says so. A booking that overlaps another
  scheduled appointment for the same provider is refused by the server (409); the form
  keeps what was entered and explains it. No alternative times are suggested.
- **Booking** (admin, scheduler): patient and provider are chosen from the directory, then a
  confirmation step shows what will be booked before anything is sent.
- **Rescheduling and cancelling** (admin, scheduler; scheduled appointments only). The
  backend's `PUT` replaces status and reason as well as the times, so a reschedule reads the
  appointment again just before writing and refuses one that is no longer scheduled at that
  moment; otherwise it resends the status (`scheduled`) and reason it just read. The backend
  has no conditional write, so a change made between that read and the update (for example a
  concurrent cancellation) can still be overwritten, and in that rare case a just-cancelled
  appointment could be reopened. Cancelling is idempotent and acts on the appointment's ID
  from the list as loaded, without a fresh read, so an appointment that someone else has
  moved since the list loaded is cancelled at its new time. The backend states no rules for
  other status changes, so none are offered; completed and cancelled appointments are not
  changed from the screen. Cancelling asks first and cannot be undone here.
- **Unknown outcomes.** If a write gets no response, times out or fails with a server
  error, the dialog says it could not confirm whether the change was saved, never resends,
  keeps the submit disabled and offers to check the appointment (or refresh the schedule)
  or start over.
- **Clinicians** see the schedule without any change controls, with one line saying why.

## Providers

The Providers page is a searchable directory with a detail view for each
provider.

![Provider directory in demo mode, showing synthetic provider cards with specialty, credentials, location, availability, phone and email](../docs/images/providers-demo.png)

*Demo mode: synthetic records bundled with the dashboard.*

![Provider directory in API mode, showing three synthetic providers from the backend with specialty, phone and email only](../docs/images/providers-api.png)

*API mode: synthetic records read from `GET /providers` on a local backend. Fields the
backend does not store are not shown.*

| | Demo mode | API mode |
|---|---|---|
| Directory | Synthetic records, filtered in the browser | `GET /providers`, one server page of 24 at a time |
| Detail view | Synthetic record | `GET /providers/{id}`, re-read when opened |
| Search | Name, specialty, department, location | Name: beginning of the first or last name (`name`) |
| Specialty filter | List of specialties | Beginning of the specialty (`specialty`), typed |
| Accepting-new-patients filter | Yes | Hidden: the backend does not store it |
| Refresh | Reloads the demo data | Reloads the current page from the API |

Every signed-in role (`admin`, `clinician`, `scheduler`, `viewer`) has the
backend `providers:read` permission. The backend provider model has only
`id`, `first_name`, `last_name`, `specialty`, `email`, `phone` and
`created_at`; email and phone are optional and are shown as "not on file"
when missing. Credentials, department, location and new-patient availability
exist only in demo data and are never shown for API records.

In API mode the page searches and pages on the server and never downloads
the whole directory:

- **Search:** `name` and `specialty` are case-insensitive prefix matches, the
  only provider search the backend supports. Typing searches after a short
  pause and Enter searches at once; a new search starts from the first page.
  A newer search or page cancels the older request, so a late response never
  replaces the current results.
- **Paging:** 24 providers per page (it fills the 2-, 3- and 4-column grids)
  with `limit`/`offset`; the total is the backend's `X-Total-Count`. If the
  total shrinks below the current page, the last page is shown.
- **Errors:** a failed or malformed response, including a page without a
  valid `X-Total-Count`, shows an error with a retry button and never falls
  back to demo data or a guessed total. A refused role (403) shows the
  access-denied state; a rejected token (401) ends the session. A role the
  dashboard does not recognise is refused before any provider request.
- If a provider is deleted after the list loaded, opening it shows a "no
  longer exists" message with a button to refresh the directory.

The backend also has `POST /providers`, `PUT /providers/{id}` and
`DELETE /providers/{id}` (admin only). The dashboard does not call them: the
Providers page is read-only.

## FHIR Explorer / HL7 Integration

**FHIR Explorer (API mode).** Read-only: it sends `GET` searches and reads and never creates or
changes a resource.

- Resource types: Patient (needs `patients:read`), Practitioner and PractitionerRole
  (`providers:read`). A role is offered only the types it may read, so a viewer sees the two
  practitioner types and no Patient request is ever sent for it.
- Search parameters are exactly the ones the backend supports: Patient `family`, `given`,
  `identifier`; Practitioner `family`, `given`; PractitionerRole `specialty`. The page size is
  fixed at 10 (`_count`). Searches run on Search or Enter; the Bundle's `total` is shown as
  "N matches".
- Next and Previous follow the Bundle's own links, and only after `api/fhir.ts` has checked that a
  link is the same search on the configured API. A Bundle with any other link is rejected as an
  invalid response and nothing is requested, so the bearer token is never sent elsewhere.
- Each result shows the fields it has (name, gender, birth date, identifier; practitioner
  contact points; role specialty and active flag) and omits the rest. "View resource" reads the
  resource and shows its fields and, in a collapsed block, the JSON as received.
- "Server capabilities" fetches `GET /fhir/metadata` (public) only when opened and lists the
  version, resource types, interactions and search parameters the server states. It is a
  summary of the server's report, not a conformance claim.
- Errors (OperationOutcome included) are shown with fixed messages, never the server's text. A
  404 on read says the resource no longer exists; a 403 shows the access-denied state for that type.
- The resource table, the example request and response are static documentation under
  "Examples and reference (not live results)". There is no Appointment resource.

**HL7 Integration (API mode, administrators).** Lists `GET /hl7/messages`: when a message was
received (local time, with the zone named once), its type, the status string as the backend sent
it, sending application and facility, and ID. The endpoint returns no message content or patient
data, so none is shown, and the page cannot submit a message (`POST /hl7/adt` is not used).

- The endpoint sends no total, so the page states the visible range only ("Showing 26–50"). Next is
  a hint: when the following page is empty the page says "No further messages" and stays put.
- Filters are applied on the server: message type (`ADT^A04`, `ADT^A08`), sending application and
  facility (exact text), and a received-from / received-to range entered in local time and sent
  as an ISO instant. An end that is not after the start is refused before any request. Applying
  a filter returns to the first page.
- Message types are labelled ("ADT^A04 · Register patient"); any other type or status is shown
  exactly as received. Other roles see the access-denied state and no request is sent.
- The processing pipeline, supported-types list and sample message are static, labelled
  "Educational example (not live data)".

## Audit logs

In demo mode the page stays an informational "planned feature" view and shows no
events. In API mode, administrators (`audit:read`) see the events from
`GET /audit-logs`; every other role (and an unrecognised one) gets the
access-denied state and no request is sent.

- Filters are the ones the backend supports: action, resource type and resource
  ID (exact match, up to 100 characters), outcome, user ID (1 to 2147483647), and
  a From / To date and time. They apply on Search or Enter, never while typing; an
  invalid entry is explained inline and nothing is sent. A new filter set starts
  at the first page.
- The backend sends **no total**, so paging is Previous / Next in pages of 50 with
  the visible range ("Showing 51-100"), never a total or page count. Next is only a
  hint: if the following page is empty the current page stays and the page says "No
  further events".
- Events are shown newest first, as the server orders them. Times are converted
  from the offset in the value to your time zone, which is named once. Users are
  shown as "User #id" (no lookup) or "No user recorded" when there is none.
  Actions are shown as written, with a friendlier label only for a few known ones.
- The endpoint does not return `details`, and the page never shows it. There is no
  export. The page states that it does not verify integrity or retention.

## Dashboard

In demo mode the Dashboard shows:

- **Summary cards** for patients, providers, upcoming appointments and HL7
  message volume, each linking to its page.
- **Charts** for appointment activity (14 days, by status), patient
  registrations (12 months, by source), HL7 message processing (24 hours,
  accepted and rejected) and patient demographics (gender or age group).
  Hover a bar for exact values; the same numbers are available to screen
  readers as tables.
- **Today's schedule** and **recent activity**.
- **System status** and a **Refresh** button with the time of the last
  successful refresh.

The charts are built from plain HTML and CSS, with no chart library. Every
figure is computed from the synthetic records in `src/data/demo/`.

In API mode the Dashboard reads only the backend's aggregate endpoints,
`GET /dashboard/summary` and `GET /dashboard/trends`, plus `GET /health` for
System status. It never loads patient or provider lists to compute figures.

- **Who sees it:** the analytics need `dashboard:read` (admin, clinician).
  For a scheduler or viewer they are not mounted and nothing is requested
  from the dashboard endpoints; the page explains why and still shows System
  status.
- **Sections:** the backend leaves out each section the role may not see (a
  clinician receives no HL7 figures). A left-out section is listed as not
  included; it is never shown as zero. Zero is shown only when the backend
  returned zero. The interface also drops any section the role lacks the
  permission for, even if a response contains it; the backend remains the
  security boundary.
- **Summary:** patient total with gender and age-group breakdowns, provider
  total, appointments starting today, scheduled appointments starting within
  the next 168 hours, appointments by current status, and processed HL7
  messages today, in total and by message type.
- **Trends:** daily counts of appointments by start date (shown with their
  current status: this is not a history of status changes), processed HL7
  messages by receipt date, and provider records created. The range is 7, 30
  (the backend default) or 90 days, or a custom range of at most 90 days
  ending no later than today; it is checked before any request. Ranges other
  than the default are computed from the server's date (from the summary, or
  from the default trends response if the summary failed) and are unavailable
  until it is known. A response for a different window than the one requested
  is rejected. Changing the range requests trends only, and an earlier range's
  response can never replace the current one.
- **Time:** every date is a UTC calendar date, labelled so, and the page shows
  the server's `as_of` time.
- **Failures:** the summary and trends load and fail independently, each with
  its own retry. There is no activity-feed endpoint, so that section is not
  shown in API mode.
The health endpoint does not report on the database or the HL7/FHIR
endpoints, so System status marks them "Not reported" instead of healthy.

## Tests

```bash
npm test
```

Vitest runs in Node (no browser required). Tests live next to the code they
cover (`src/**/*.test.ts`, and `*.test.tsx` for components) and stub `fetch`, so
they never call a real server. Component tests opt in to a simulated DOM with a
`// @vitest-environment jsdom` comment and use Testing Library; `vitest-axe`
runs automated accessibility checks on rendered pages (colour contrast cannot be
computed in jsdom and is excluded there):

- `App.test.tsx` — route guards, role-aware navigation, sign-in, sign-out,
  expiry, 401 and 403 handling, removal of patient data, accessibility checks
- `auth/access.test.ts` — the access decision for every route and every role
- `auth/permissions.test.ts` — the permission mirror against `permissions.py`,
  and the parser rejecting any definition it does not support
- `services/authorizedRequest.test.ts` — session handling for authenticated
  requests: 401, 403, concurrent and stale responses, failed sign-in, expiry
- `preview-csp.test.ts` — the `vite preview` Content-Security-Policy

- `config/api.test.ts` — demo/API mode selection and base URL handling
- `services/http.test.ts` — request building and HTTP/network/timeout error mapping
- `services/auth.test.ts` — sign-in, invalid responses, expiry and sign-out
- `services/patientMapper.test.ts` — validation and snake_case → camelCase mapping
- `services/patients.test.ts` — demo vs API retrieval, 401/403, retries, invalid data
- `api/patients.test.ts` — patient read, create and update requests, 404, invalid records
- `lib/patientForm.test.ts` — registration and edit form rules and messages
- `pages/PatientsPage.api.test.tsx` — API-mode patient management: server search and
  paging, stale responses, profile, registration, editing and role-based actions
- `services/providerMapper.test.ts` — provider validation, optional fields, mapping
- `services/providers.test.ts` — provider list and detail: demo vs API, 401/403/404, network, invalid data
- `lib/providerFilters.test.ts` — demo provider search, specialty and availability filters
- `pages/ProvidersPage.api.test.tsx` — API-mode provider directory: server search and
  paging, superseded and out-of-order responses, refresh, errors, sessions, roles and
  the read-only detail dialog
- `pages/ProvidersPage.test.tsx` — demo-mode provider directory: synthetic records, no requests
- `pages/AuditLogsPage.api.test.tsx` — API-mode audit page: roles and zero requests, filters,
  paging without a total, stale responses, sessions, display and errors
- `lib/auditDisplay.test.ts` — audit filter validation, time and label helpers
- `services/dashboardTrends.test.ts` — chart aggregations (months, days, hours, demographics,
  providers by specialty)
- `services/systemStatus.test.ts` — health reporting, including unreachable and unhealthy APIs
- `theme/theme.test.ts` — theme storage (missing, corrupt, unavailable), resolution, and
  agreement of `public/theme-init.js` with the runtime module
- `theme/useThemePreference.test.tsx` — applying, saving, following the OS under System,
  other tabs, storage failure
- `lib/calendar.test.ts` — calendar date arithmetic (weeks, month grids, month clamping,
  view ranges and titles) and compact month-cell times
- `pages/AppointmentsPage.api.test.tsx`, `api/appointments.mutations.test.ts` and
  `lib/appointmentTime.test.ts` — API-mode appointments: filters and paging, the live calendar
  range, booking, rescheduling, cancelling, unknown outcomes, permissions, sessions and time zones
- `pages/AppointmentsPage.calendar.test.tsx` — the read-only appointment calendar: month,
  week and day views, keyboard movement between days, filters, details and the upcoming
  summary
- `pages/OverviewPage.demo.test.tsx` — the demo dashboard's providers-by-specialty list and
  the system status placed beside the activity feed
- `pages/SettingsPage.test.tsx` — Settings → Appearance, the only theme control (labelled
  choices, selected state, arrow keys), and restoring default preferences
- `components/layout/AppShell.test.tsx` — page widths per route, the navigation drawer's focus
  handling, and no theme control in the header or drawer
- `pages/AuditLogsPage.test.tsx` — the audit table's columns, outcome presentation and focusable
  scroll region, with no fabricated events
- `pages/Hl7IntegrationPage.test.tsx` — the HL7 sample's segment breakdown
- `pages/FhirExplorerPage.api.test.tsx`, `pages/Hl7IntegrationPage.api.test.tsx`, `lib/fhirDisplay.test.ts`,
  `api/fhir.capability.test.ts` — the live FHIR Explorer and HL7 activity against synthetic servers:
  supported searches only, validated paging links, read-only views, filters, no-total paging,
  permissions, sessions, stale responses and failures

The backend has its own test suite, which creates and drops a disposable
PostgreSQL database for every run. See
[docs/development-and-testing.md](../docs/development-and-testing.md).

`npm test` runs through `scripts/vitest.mjs`, which normalises the Windows
drive-letter case of the working directory. Without it, Vitest fails every
suite with "failed to find the current suite" when started from a terminal
that reports `c:\` instead of `C:\`.

## Project structure

```
src/
  api/          typed API layer: response validation, pagination results,
                dashboard, appointments, patient/provider search, HL7 and
                audit activity, FHIR search with safe link following
  components/   layout (sidebar, top bar, theme choice), ui primitives,
                charts, dashboard cards, appointment calendar, auth,
                domain badges
  config/       data source and API base URL
  content/      educational FHIR and HL7 examples (documentation only,
                never used as data)
  data/demo/    synthetic demo records (demo builds only, via load.ts)
  auth/         route access policy, route guard, permission mirror
  hooks/        async data loading, hash routing, auth session
  lib/          formatting, dates, calendar arithmetic, class-name helpers
  pages/        one component per route
  theme/        Light / Dark / System preference (storage, OS preference, shared
                state); public/theme-init.js applies it before the first paint
  services/     data access: demo data, HTTP client, auth session,
                authorized requests, patient mapping, dashboard aggregations,
                system status
  test/         test helpers (the permissions.py reader)
  types/        domain models
```

Pages talk to `src/services/` and `src/api/`, never to `fetch` directly. Every
authenticated call goes through `services/authorizedRequest.ts`, so session
expiry and the discarding of responses from an ended session work the same
everywhere. Requests accept an `AbortSignal`; `useAsync` cancels the previous
request when a newer one starts or the page unmounts, ignores stale results,
and never shows a cancellation as an error. Errors are `ApiError`s with a
`kind` (`unauthorized`, `forbidden`, `not_found`, `validation`, `conflict`,
`rate_limited`, `server`, `network`, `timeout`, `cancelled`,
`invalid_response`, `unavailable`). Failed requests are never retried
automatically, and nothing is cached between page visits.

Error messages shown to users are written by this client. Backend text is
shown only when it exactly matches one of the backend's fixed messages (for
example "Patient not found"), and validation errors are rebuilt from their
structured type and a label this client owns for each request field it
recognises (`services/errorMessages.ts`); an unknown field reads "A value",
and anything else
gets a generic message, so identifiers, submitted values or internal errors
in a response never reach the screen. Redirects are not followed, so the
access token is only ever sent to the configured API.

## Troubleshooting

**Styles missing, icons or the logo enormous.** The page is loading without
Tailwind's utility classes. If `npm run build` produces a normal-looking app,
the source is fine and the running dev server is stale. Stop it (Ctrl+C) and
start it again with `npm run dev`. This can happen after dependencies or
`vite.config.ts` change while the server is running.

**Blank page, with a console error such as "does not provide an export
named …".** Same cause: the dev server cached a file while it was being
rewritten, for example during a branch switch. Restart it.

**"Could not reach the MediBridge API".** Check that the backend is running,
that `VITE_API_BASE_URL=/api` is set, and that `API_PROXY_TARGET` points at
the backend.

**API requests go to the wrong place on Windows / Git Bash.** Git Bash
rewrites inline values such as `VITE_API_BASE_URL=/api npm run dev` into a
Windows path (`C:/Program Files/Git/api`). The app rejects such values and
falls back to `http://localhost:8000` with a console warning. Put the setting
in `.env.local` instead, or prefix the command with `MSYS_NO_PATHCONV=1`.

**Signed out unexpectedly.** The token expired or the backend rejected it.
Sign in again.

## Known limitations

- In an API-mode build the Dashboard, Patients, Providers, Appointments, FHIR Explorer, HL7 Integration and Audit Logs pages read live data. Only
  Settings, which is saved in the browser, does not. Each page is limited to the operations the backend supports and to what the signed-in role may
  read; the sections above give the limits of each.
- The Providers page is read-only. Creating, editing and deleting providers
  is supported by the backend for admins but has no screen in the dashboard.
- Provider and patient name searches match the beginning of a name only;
  the backend has no full-text search, so a full name such as "Elena Vasquez"
  matches nothing. Provider specialties are typed, not chosen from a list,
  because the backend has no endpoint that lists them. API-mode providers are
  listed in the backend's order (provider ID), not alphabetically: sorting one
  server page in the browser would misorder the directory across pages.
- Patient edits are not versioned by the backend: the last save wins.
  Deleting patients has no screen.
- The API returns five patient fields. MRN, contact details, care status,
  primary provider, visit history and registration date are demo-only.
- There are no refresh tokens. Users sign in again after the token expires or
  the page reloads.
- The `/api` proxy exists only in Vite's dev and preview servers. Production
  needs a reverse proxy or `CORS_ALLOWED_ORIGINS` on the backend.
- The access token can be read by any script running in the dashboard's
  origin. A Content-Security-Policy on the production host reduces that risk;
  the repository provides one for `vite preview` only.
- Signing out does not revoke the token at the server (see Authentication).
- Component tests run in jsdom, not a real browser; there are no end-to-end or
  browser tests yet, and colour contrast is not checked automatically.
- Accessibility linting (`eslint-plugin-jsx-a11y`) is deferred: its current
  release does not support ESLint 10. Until it does, accessibility is checked
  by the `vitest-axe` tests and by review, and it remains a requirement for
  later frontend work.

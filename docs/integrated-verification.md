# Integrated verification of the Phase 6 frontend against the real backend

This page records one run of the Phase 6 frontend (API mode) against the real FastAPI backend and a
PostgreSQL database loaded with the [synthetic dataset](synthetic-data.md). It states what was done, what
was measured and what was found. It is evidence about that run, not a certification: it does not show
that MediBridge is production-ready, compliant with any regulation, conformant to the FHIR or HL7
specifications beyond what is listed, or conformant to WCAG.

## Environment

| | |
|---|---|
| Backend | The repository's FastAPI application under `uvicorn`, development settings, default rate limits |
| Database | PostgreSQL 18.6 on the same Windows machine, a database created only for the run, migrated with Alembic, authorized and loaded with `seed_synthetic_dataset.py` (1,000 patients, 50 providers, 5,000 appointments, 10,000 HL7 messages, 15,000 audit events), then dropped |
| Frontend | The production build with `VITE_DATA_SOURCE=api`, served by `vite preview` with its content security policy |
| Browser | Google Chrome 158 (headless), driven over the DevTools protocol; Node 26 |
| Users | One user per role (administrator, clinician, scheduler, viewer), created for the run |
| Data written during the run | 14 patients, 6 providers, 21 appointments, 4 HL7 messages and 83 audit events more than the dataset; these were created by the checks themselves through the real APIs and the real UI |

Everything ran on one machine over the loopback interface. Timings therefore show the application's own
cost, not network or production-hardware behaviour.

## What was checked

**API (109 checks, all passing).** Sign-in, invalid and unknown credentials, token tampering, the
role-by-endpoint matrix for reads and writes, dashboard figures against SQL counts, patient, provider and
appointment search, paging and bounds, validation and conflict errors, DST-boundary instants, eight
concurrent identical bookings (exactly one succeeded), HL7 ADT^A04 and malformed input, FHIR capability,
search, paging and unsupported resources, audit filters and the absence of sensitive content, immediate
revocation of a deactivated account's token, security headers, CORS for the frontend origin and a foreign
origin, oversized and malformed bodies, and response times.

**Browser (198 page audits, 3 themes).** Every page (sign-in, dashboard, patients, providers,
appointments, FHIR, HL7, audit logs, settings) plus the register dialog, patient profile drawer,
appointment calendar, booking dialog and provider detail dialog, at 1440 px, tablet (834 px), mobile
(390 px) and widths equivalent to 150% and 200% browser zoom, in Light, Dark and System (dark) themes. Each
audit ran axe-core with the WCAG 2 A/AA, 2.1 and 2.2 AA rule tags, measured horizontal overflow and the
share of text under 13 px, and recorded content-security-policy violations and console messages.

**Browser workflows (real backend, real UI).** Wrong-password and unknown-user messages are identical;
sign-out clears the page and Back does not reveal data; no token, password or cookie is persisted;
navigation and direct URLs for every role, with no request sent for a page the role cannot open; session
isolation between two users; revocation of a signed-in user's account ends their session on the next
request; token expiry (a one-minute token) ends the session by itself; patient search by name and by
identifier, paging, registration, edit and client-side validation; appointment booking, overlap refusal,
reschedule and cancel, each checked against the database and the audit trail; double clicks send one
request; login rate limiting is explained to the user; rapid navigation shows only the final page.

## Findings

Fixed in the frontend, test first (see the pull request):

| Finding | Where it showed | Fix |
|---|---|---|
| The patient and provider choices in the booking dialog had an accessible name ("Select Mira Eriksen") that did not contain their visible text ("Mira Eriksen Patient ID 1"); axe reported `label-content-name-mismatch` (serious) on every result button (3 to 16 per page view, in every theme and size) | Booking dialog | The name now contains the visible text, and the text content carries the separating space |
| The patient profile drawer's scrolling area could not be reached by keyboard when its content had no control to focus; axe reported `scrollable-region-focusable` at 200% zoom | Drawer at 200% | The drawer body is a focusable, labelled region |
| The booking review said "Times are in America/Chicago (UTC-06:00)" for a September appointment booked in December, using today's offset rather than the appointment's (UTC-05:00) | Booking and reschedule review | The review names the offset in force at the appointment, and both offsets when a reschedule crosses a clock change |

After the fixes, the 198 audits report no axe violations, no horizontal overflow, no policy violations and
no console messages. Automated checks find only part of what a person or assistive technology would;
this result does not establish WCAG conformance.

Observed in the backend or the design, not changed (no backend change was authorized):

- `GET /audit-logs` and `GET /hl7/messages` return `{limit, offset, items}` without a total, so those pages
  show "Showing 1–50" and cannot say how many events exist.
- `PUT /appointments/{id}` accepts `status: scheduled` for a cancelled appointment, so the backend allows a
  cancelled appointment to be revived. The frontend only offers rescheduling of scheduled appointments.
- Appointment instants are returned in the database session's time zone (here America/Chicago, `-05:00` or
  `-06:00`), not as UTC. The frontend parses the offset correctly; other clients must too.
- Login is limited to 10 requests per minute per client address. Repeated verification runs hit it (HTTP
  429, shown to the user as "Too many requests were sent to the MediBridge API. Wait a moment and try
  again."), which also means a shared office address can lock its own users out for up to a minute.
- Because the frontend and the API are on different origins in this setup, the browser sends a CORS
  preflight (`OPTIONS`) before every list request with a new query string: five page turns cost five `GET`
  and five `OPTIONS` requests. A same-origin deployment would not.
- The toolbar and list descriptions on the appointments page state the zone with today's offset
  (e.g. "America/Chicago (UTC-06:00)"), although a summer appointment is shown at `-05:00`. Only the
  booking review was corrected. This is cosmetic.
- The access token is kept in memory only (nothing in local storage, session storage or cookies), so a page
  reload signs the user out; this is documented behaviour.

## Measurements

Local, single machine, one browser; use for relative comparison only.

| Measure | Result |
|---|---|
| Production bundle | JavaScript 427.0 kB (126.2 kB gzip), CSS 44.8 kB (9.1 kB gzip), one JavaScript chunk, no code splitting |
| Initial load (sign-in page) | DOMContentLoaded 42 ms, load 43 ms, four resources, about 137 kB transferred |
| Page ready after navigation (admin, real data) | 108 to 127 ms for each of dashboard, patients, providers, appointments, FHIR, HL7 and audit logs (the polling step is 100 ms) |
| DOM size | 549 to 1,141 elements per page at 25 rows |
| API response time seen by the client (median of 15) | 15 ms for the FHIR capability statement and 24 to 31 ms for every list, search, dashboard and other FHIR endpoint, including the deepest audit offset (14,000) and a 100-row patient page; the server's own access log shows 8 to 10 ms |
| Response sizes | 0.1 to 10 kB for every page of results (25 rows: 2.5 kB patients, 7.7 kB appointments with details, 4.3 kB audit) |
| Requests | One list request per page view (plus the CORS preflight); the dashboard makes two data requests |
| Concurrency | Eight concurrent identical appointment creations: one created, seven refused as conflicts |

## Not covered

A screen reader or other assistive technology was not used. Only Chrome was used; Firefox and Safari were
not. "Zoom" was emulated by viewport width, not by the browser's zoom control. There was no load or soak
test, no test over a real network, no production build of the backend, and no penetration test. The
screenshots were captured for every audit but only two were looked at by eye (the dark dashboard and the
light mobile appointments list, both legible; on mobile the table's right-hand columns scroll inside
their container).

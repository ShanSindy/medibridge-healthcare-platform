# Portfolio demonstration and accessibility verification plan (proposed)

Status: **plan only.** No human, screen-reader, multi-browser or penetration-test verification has
been performed. The application is a demonstration with synthetic data. It is not a certified medical
product, not production-ready, and makes no regulatory or accessibility-conformance claim.

## Demonstration outline (about 10 minutes)

1. Scope and limits first: what exists, what is synthetic, what is not claimed (this plan's status block).
2. Sign in as an operator; show the dashboard and the role-based permissions.
3. Patients: search, paging, create and edit with validation messages.
4. Appointments: create, reschedule, then **conflict handling**: two sessions edit the same visit, the
   second receives a clear message, re-reads, and confirms again; a completed visit cannot be changed.
5. Times: the display zone is named, appointments across a clock change show the right offset.
6. Audit log and HL7 message views; the interoperability limits (`docs/interoperability.md`).
7. Operations: `/health` versus `/ready`, a stopped database turning readiness to 503 while the page
   explains the failure; rate limiting on login.
8. Honest close: the known limitations table (`docs/security.md`) and what is untested.

Data: the synthetic dataset only (`docs/synthetic-data.md`). Screenshots and recordings must not show
secrets, tokens, local paths, hostnames or database names.

## Accessibility verification plan

Automated checks run in CI today; they find only a subset of problems. The plan adds checks that
**have not yet been done**:

| Check | Method | Done |
|---|---|---|
| Keyboard only: every task completable, visible focus, no trap, dialogs return focus | manual run through the outline | no |
| Screen reader: sign in, patient search, appointment edit, conflict message announcement | NVDA with a desktop browser; VoiceOver with Safari if available | no |
| Zoom and reflow: 200% and 400% zoom, narrow viewport, no loss of function | manual | no |
| Contrast: text and controls in light and dark themes | tool plus manual review | partly (design-system checks) |
| Reduced motion and forced colours | OS settings | no |
| Error and status messages: programmatic association and live-region behaviour | manual with the screen reader | no |
| Multiple browsers: current Chrome, Edge, Firefox, Safari | manual outline run | no (one headless Edge run only) |

Record per check: date, tool and version, browser, result, defects with steps. Only checked items may be
described as verified; the wording is "checked with X on date" and never "WCAG conformant" unless a
complete conformance evaluation has been done by a qualified person.

## Readiness assessment structure (for the final write-up)

A table with one row per claim, columns: claim, evidence link (test, evidence file or document),
state (verified locally / verified in cloud / untested), and limitation. Any row without evidence is
marked untested, not omitted.

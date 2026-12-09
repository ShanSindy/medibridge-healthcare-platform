# Frontend design system

The frontend's visual language is defined once, as Tailwind CSS 4 theme tokens in
[`frontend/src/index.css`](../frontend/src/index.css), and applied through a small set of
shared components in `frontend/src/components/ui/` and `frontend/src/components/layout/`.
Pages use tokens such as `bg-surface`, `text-ink-muted` and `rounded-panel` rather than raw
palette classes, so a colour or radius changes in one place.

The target is WCAG 2.2 level AA. The checks behind that, and their limits, are listed under
[Verification](#verification) below.

## Tokens

| Group | Tokens | Notes |
|---|---|---|
| Surfaces | `canvas`, `surface`, `surface-sunken`, `surface-hover` | Page background, cards, inset areas, hover. |
| Text | `ink`, `ink-secondary`, `ink-muted`, `ink-disabled`, `ink-inverse` | `ink-disabled` only for inactive controls. |
| Lines | `line-subtle`, `line`, `line-strong`, `line-control` | `line-control` is the form-control boundary (≥ 3:1). |
| Accent | `accent`, `accent-hover`, `accent-subtle`, `accent-line`, `accent-ink`, `focus` | Teal; primary actions, links, current page, focus. |
| Status | `{success,warning,danger,info,neutral}-{bg,line,fg}`, `danger-hover` | Background, border and text/icon colour per status. |
| Charts | `chart-1`, `chart-2`, `chart-3`, `chart-critical` | Categorical marks in fixed order; `chart-critical` only for failed/rejected counts, always with a label. Used through `lib/chartColors.ts`. |
| Code | `code-bg`, `code-line`, `code-ink`, `code-muted` | Code samples: a dark panel in both themes. |
| Brand mark | `brand-mark`, `brand-mark-cross`, `brand-mark-arc` | SVG fills of the logo (`fill-*`/`stroke-*` classes). |
| Overlay | `overlay` | Scrim behind dialogs and the navigation drawer. |
| Type | `text-xs` 13 px, `text-sm` 15 px (body), `text-base` 16 px, `text-overline` 12 px, `text-section` 16 px, `text-page-title` 26 px | `text-xs` and `text-sm` are raised from Tailwind's 12/14 px. Nothing smaller than 13 px except 12 px uppercase overline labels (navigation section names, the brand subtitle, the patient profile's section heading). All in rem, so browser zoom and font-size settings scale them. System font stack, no web font. |
| Radii | `rounded-control` (0.5 rem), `rounded-panel` (0.75 rem) | Controls and nav items; cards, dialogs, states. |
| Elevation | `shadow-panel`, `shadow-raised`, `shadow-overlay` | Resting cards; hover and menus; dialogs and drawer. |
| Layout | `w-sidebar` (16 rem), `w-rail` (4.5 rem), `h-header` (4 rem) | Shell dimensions. |
| Motion | `ease-standard` | Short functional transitions only. |

Components use only these semantic tokens; the raw `navy` and `brand` ramps in `index.css` are
palette sources, not used by components, and no component contains a hex colour.

Rules that apply everywhere:

- **Status is never colour alone.** `Badge` with `icon` adds a distinct shape per tone
  (neutral −, info i, success ✓, warning △, danger ×) and always carries a text label.
- **One focus indicator.** A 2 px `focus` outline with a 2 px offset on every focusable
  element (`:focus-visible`), defined in the base layer so new elements get it by default.
- **Reduced motion.** Under `prefers-reduced-motion: reduce`, animations and transitions
  are effectively disabled.

## Themes

Light, Dark and System (follow the device). System is the default.

- **Where to choose:** Settings → Appearance only, the first section of Settings. Settings is
  open to every role and in demo mode, so everyone can reach it. Three cards (icon, label,
  one-line description) form a native radio group; the chosen card is outlined and says
  "Selected". A choice applies at once and needs no saving. The header and the navigation
  drawer have no theme control.
- **What is stored:** only the choice, in this browser's `localStorage` under
  `medibridge.theme` (`light`, `dark` or `system`). Nothing about the user or the session.
  A missing, unreadable or unrecognised value means System; if storage is unavailable the
  choice still applies until the page is reloaded (Settings says so). Restoring default
  settings does not change the theme. A choice made in another tab is followed.
- **System** follows `prefers-color-scheme`, including changes while the page is open.
- **No flash of the wrong theme:** `public/theme-init.js`, a same-origin classic script in
  `<head>`, sets `data-theme` on `<html>` before the stylesheet and the app load. It is a file,
  not inline code, so the Content-Security-Policy keeps `script-src 'self'` without
  `'unsafe-inline'`. `src/theme/theme.ts` applies the same rules at runtime; a test runs the
  script and checks it agrees with the module for every stored value.
- **How:** light values are the `@theme` tokens; dark values override the same variables
  under `:root[data-theme='dark']`, which also sets `color-scheme: dark` for native controls
  and scrollbars. Dark surfaces are neutral blue-grey (`#0f141c` page, `#161d28` cards), not
  black; accent, status and chart colours are lighter and less saturated.

### Contrast

Ratios computed from the token values (WCAG 2.x relative luminance) for both themes; every
text token against every surface token is checked (53 checks per theme), these are the main
pairs. Light / dark:

| Foreground | Background | Light | Dark | Required |
|---|---|---|---|---|
| `ink` | `surface` / `canvas` | 16.99 / 15.97 | 14.26 / 15.56 | 4.5 |
| `ink-secondary` | `surface` | 8.95 | 10.44 | 4.5 |
| `ink-muted` | `surface` / `canvas` / `surface-sunken` / `surface-hover` | 5.94 / 5.58 / 5.38 / 5.09 | 6.94 / 7.57 / 7.30 / 6.09 | 4.5 |
| `accent-ink` (links) | `surface` / `accent-subtle` | 7.12 / 6.68 | 9.56 / 7.97 | 4.5 |
| `ink-inverse` | `accent` / `accent-hover` (primary button) | 5.14 / 7.12 | 7.27 / 8.88 | 4.5 |
| `ink-inverse` | `danger-fg` (danger button) | 7.49 | 8.17 | 4.5 |
| `success-fg` / `warning-fg` / `danger-fg` / `info-fg` / `neutral-fg` | matching `-bg` | 6.62 / 6.90 / 6.74 / 7.69 / 8.12 | 8.39 / 9.24 / 7.36 / 8.56 / 9.63 | 4.5 |
| `code-ink` / `code-muted` | `code-bg` | 15.48 / 8.54 | 15.17 / 7.26 | 4.5 |
| `line-control` (field borders) | `surface` | 3.64 | 4.41 | 3 (non-text) |
| `focus` | `surface` / `canvas` / `surface-sunken` | 5.14 / 4.84 / 4.66 | 8.14 / 8.88 / 8.57 | 3 (non-text) |
| `chart-1` / `chart-2` / `chart-3` / `chart-critical` | `surface` | 3.27 / 4.69 / 3.04 / 3.76 | 6.55 / 8.80 / 7.36 / 5.91 | 3 (non-text) |
| `ink-disabled` | `surface` | 2.56 | — | exempt (inactive) |

Chart colours are never the only carrier of meaning: every chart has a legend for two or
more series, a tooltip with the values, and the same numbers as a table for assistive
technology.

Series that share a chart are also kept apart for colour-vision deficiency. The OKLab distance
(×100) between each pair, under normal vision and simulated protanopia, deuteranopia and
tritanopia (Machado 2009, full severity), is at least 8 in both themes. The closest pairs are
`chart-1`/`chart-critical` under deuteranopia (8.2 light, 8.0 dark) and `chart-1`/`chart-2`
under tritanopia (9.0 light, 10.6 dark). Dark `chart-2` is a lighter blue than the light theme's
for this reason: at similar lightness the dark teal and blue fell to 4.3 under tritanopia.

## Application shell

| Width | Navigation |
|---|---|
| below 768 px (`md`) | Menu button in the header opens a navigation drawer. |
| 768–1023 px (`md`–`lg`) | Icon rail; each icon has an accessible name and a tooltip on hover and keyboard focus. The drawer remains available for full labels. |
| 1024 px and wider (`lg`) | Full sidebar with section headings. |

The rail and the sidebar are one `nav` element ("Primary") that changes presentation, so
assistive technology sees a single primary navigation. The drawer is a modal dialog: focus
moves to its close button, Tab is kept inside, page scrolling is locked, and Escape, the
close button or the backdrop close it and return focus to the menu button. Choosing a
destination closes it and focus moves to the new page's main region. It also closes if the
viewport grows to the sidebar layout.

Each route sets a page width in `routes.ts`, and every page starts at the same left edge as the
breadcrumb (the main column is not centred):

| Layout | Maximum | Pages |
|---|---|---|
| `wide` | 120 rem (1920 px) | Dashboard, Patients, Providers, Appointments, Audit logs |
| `standard` | 96 rem (1536 px) | FHIR Explorer, HL7 integration |
| `narrow` | 64 rem (1024 px) | Settings (a form keeps a comfortable line length) |

Page descriptions keep a reading width. Provider cards add a fourth column from 1792 px. Below
640 px the header drops the "Not signed in" text (the page shows the sign-in form) and the
brand mark, so the page name stays readable.

The sidebar groups pages under Workspace, Clinical, Integrations and Administration. Group
headings are 13 px sentence case in the muted ink; links are 40 px tall with 18 px icons, and
the current page has the accent background, semibold text and a bar on its left edge. The
drawer's navigation is named "Menu" so it is not confused with the rail's "Primary" landmark
at tablet widths, where both are on the page.

Clinical pages share one toolbar pattern: labelled search and filter controls on the left, and
the result count (and the data source and refresh, where the page has them) on the right.
Directories that search on the server (Patients and Providers in API mode) use a labelled
`search` form instead: text fields with a hint stating the match rule, Search and Clear search
buttons, and one `role="status"` line for the result ("Showing 1–24 of 60 providers") above
the results; typing applies after a short pause and Enter applies at once.

The header shows the breadcrumb and the data mode. In API mode it also shows the signed-in
username, their role in words (an unrecognised role is shown as a warning, not as a valid
role) and a sign-out button. In demo mode it shows that sign-in is not used; no user is
invented.

Each page has one `h1` from `PageHeader`; `main` is labelled by it. Pages place their
actions next to the title with `<PageActions>`. A skip link is the first Tab stop.

## Components

| Component | File | Behaviour |
|---|---|---|
| `Button`, `IconButton` | `ui/Button.tsx` | Primary, secondary, ghost and danger; `loading` disables and sets `aria-busy`. Icon buttons are 40 px with a text label for assistive technology. |
| `Badge`, `RoleBadge` | `ui/Badge.tsx`, `auth/RoleBadge.tsx` | Status tones with icon and text. |
| Fields | `ui/FormFields.tsx` | Labelled text, search and select fields, each with a visible label above the control; `error` sets `aria-invalid` and links the message with `aria-describedby`. |
| `DataTable` | `ui/DataTable.tsx` | Captioned table; horizontally scrollable region is keyboard-focusable. Sentence-case 13 px column headings; cells 16 px apart with 20 px at the card edges. |
| `StatCard`, `StatGrid` | `ui/StatCard.tsx` | One headline number with its label and context; no decorative icon. `StatGrid` wraps cards so every row fills the width (no empty cell with five metrics), and the cards in a row share one height. |
| `SystemStatusCard` | `dashboard/SystemStatusCard.tsx` | Service checks with a status badge each. A container query lays the checks side by side when the card is at least 1024 px wide (API dashboard) and stacks them in a column (demo dashboard, beside the activity feed). |
| `BarChart`, `BarList` | `charts/` | Plain-element charts (no chart library): 13 px axis labels (every second one below 640 px), legend, value tooltip, and a data table for assistive technology inside a visually hidden wrapper (a table itself ignores the 1 px width of `.sr-only` and would widen the page). |
| `ThemeChoice` | `layout/ThemeChoice.tsx` | The Light / Dark / System native radio group in Settings → Appearance: three cards, each with an icon, its label and a one-line description; the chosen card is outlined and shows "Selected" (hidden from assistive technology, which hears the radio's checked state). Arrow keys move between choices. Warns when the browser cannot store the choice. |
| `AppointmentCalendar` | `appointments/AppointmentCalendar.tsx` | Read-only month, week and day views over the appointments it is given. Month view is a table of day buttons with one Tab stop (arrows, Home/End, Page Up/Down move the day); each day button's name gives the date, "today" and the count, and the cell's chips (short times such as "8:30a") are hidden from assistive technology. Below 1024 px a cell shows only the count. The chosen day's appointments sit under the month in up to three columns; from 1536 px they sit beside it in a list that scrolls on its own, so a busy day never makes the month taller. Appointments open a details dialog; it has no editing controls unless the page passes `detailActions` (API mode adds Reschedule and Cancel for scheduled appointments). Optional `notice`, `zoneLabel`, `busy` and `onViewportChange` let live data load the visible range and say what the calendar does not know. Visit mode, location and record number are shown only when present, so live appointments never show invented ones. Dates are local calendar dates (no 24-hour arithmetic). |
| Appointment management | `appointments/ApiAppointments.tsx`, `AppointmentFormDialog.tsx`, `CancelAppointmentDialog.tsx`, `DirectoryPicker.tsx` | API-mode list and calendar over shared filters. Booking and rescheduling are two-step dialogs (form, then a confirmation that names the people, the time and the zone); cancelling is an alert dialog with focus on "Keep appointment". Write failures keep the entered values (409) or say the outcome is unknown and block resubmission until the user checks. Status is always text and an icon, cancelled appointments are struck through, and the calendar states that empty space is not availability. `DirectoryPicker` is a server prefix search with a short result list, collapsed behind a button when used as a filter. |
| `AboutFigures` | `dashboard/AboutFigures.tsx` | A closed-by-default `<details>` explaining where dashboard figures come from, their time basis, and which sections are not shown. |
| `Pagination` | `ui/Pagination.tsx` | Previous/next with the visible range announced politely; boundary buttons stay focusable with `aria-disabled`. In demo mode it pages records already loaded; the count above a paginated table states matches ("24 patients", "7 of 24 patients match"), never that all are shown, a filter change returns to page 1, and a page beyond the end is clamped to the last page. The API-mode Patients and Providers directories page on the server (`useServerDirectory`): the total is the backend's `X-Total-Count`, the range is announced once by the directory's status line (`announce={false}`), and a page past the end falls back to the last page. |
| `PageStepper` | `ui/PageStepper.tsx` | Previous/next for the two lists whose backend sends no total (audit events, HL7 messages): states the visible range only, never a total or page count, and is hidden when there is nothing to step to. Next is a hint, so the Audit logs view keeps the current page and says "No further events" when the following page is empty. Unavailable directions stay focusable with `aria-disabled`. |
| Interoperability views | `interop/*` | FHIR Explorer and HL7 activity (API mode). The live result sits in its own card with a "Live API data" badge; the static examples sit in a separate section whose heading says they are not live. Result cards (`FhirResourceCard`) show only the fields present. Server-driven views share `useGuardedLoad`: one request at a time, a newer one aborts the previous, late answers are dropped, and the current result stays on screen (`aria-busy`) while the next loads. Paging without a total uses `PageStepper`; the FHIR pager uses `aria-disabled` Previous/Next like `Pagination`. Message statuses use a success tone only for the one value the backend documents; any other value is a neutral badge with its own text. |
| `Dialog`, `ConfirmDialog` | `ui/Dialog.tsx` | Native `<dialog>` with `showModal()`: inert background, Escape closes, focus returns to the opener. Confirmations are alert dialogs with focus on Cancel; the backdrop does not dismiss them. |
| States | `ui/States.tsx`, `auth/AccessDeniedState.tsx` | Loading (`role="status"`), skeleton, empty, error (`role="alert"`, retry) and access denied (who is signed in, their role, sign-out). |
| `PageHeader`, `PageActions` | `layout/PageHeader.tsx` | Page title, description and action region. |

## Verification

- **Automated, jsdom:** component tests for the dialogs, confirmation, pagination, drawer
  focus management, badges and page header, with axe checks (contrast excluded, because
  jsdom does not render). jsdom has no `showModal()`; `src/test/dialogStub.ts` provides only
  the open state and the close event, so modality and native Escape are not covered there.
- **Real browser (headless Chrome, synthetic data):** every page at 1920×1080, 1440×900,
  1280×800, 834×1112 and 390×844 in demo mode, and API mode signed out, as an administrator,
  a clinician (patient profile, form errors) and a viewer against a synthetic stand-in API, in
  the light theme, the dark theme and System with the device set to dark. Checks: axe (WCAG
  2.0–2.2 A/AA tags, including contrast, in each theme), horizontal overflow, CSP violations,
  console errors, the share of text below 13 px, and keyboard interaction for the skip link,
  drawer, rail tooltips, dialogs and the Settings theme choice.
- **Contrast of the tokens** in both themes: computed from `index.css` (table above).
- **Not done:** screen-reader testing, testing with users, Windows High Contrast / forced
  colours, text-spacing overrides, and browsers other than Chrome. Browser zoom was checked
  only by emulating a narrower window (see the M5.5 evidence), not with real zoom in several
  browsers. Automated checks find only part of WCAG; they do not establish conformance.

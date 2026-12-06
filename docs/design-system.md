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
| Type | `text-overline`, `text-section`, `text-page-title` | Added to Tailwind's scale; body text is `text-sm`. System font stack, no web font. |
| Radii | `rounded-control` (0.5 rem), `rounded-panel` (0.75 rem) | Controls and nav items; cards, dialogs, states. |
| Elevation | `shadow-panel`, `shadow-raised`, `shadow-overlay` | Resting cards; hover and menus; dialogs and drawer. |
| Layout | `w-sidebar` (16 rem), `w-rail` (4.5 rem), `h-header` (4 rem) | Shell dimensions. |
| Motion | `ease-standard` | Short functional transitions only. |

Rules that apply everywhere:

- **Status is never colour alone.** `Badge` with `icon` adds a distinct shape per tone
  (neutral −, info i, success ✓, warning △, danger ×) and always carries a text label.
- **One focus indicator.** A 2 px `focus` outline with a 2 px offset on every focusable
  element (`:focus-visible`), defined in the base layer so new elements get it by default.
- **Reduced motion.** Under `prefers-reduced-motion: reduce`, animations and transitions
  are effectively disabled.
- **Light scheme only.** There is no dark theme yet.

### Contrast

Ratios computed from the token values (WCAG 2.x relative luminance).

| Foreground | Background | Ratio | Required |
|---|---|---|---|
| `ink` | `surface` / `canvas` | 16.99 / 15.97 | 4.5 |
| `ink-secondary` | `surface` | 8.95 | 4.5 |
| `ink-muted` | `surface` / `canvas` / `surface-sunken` | 5.94 / 5.58 / 5.38 | 4.5 |
| `accent` (links) | `surface` | 5.14 | 4.5 |
| `accent-ink` | `accent-subtle` | 6.68 | 4.5 |
| white | `accent` / `accent-hover` (primary button) | 5.14 / 7.12 | 4.5 |
| white | `danger-fg` / `danger-hover` (danger button) | 7.49 / 9.53 | 4.5 |
| `success-fg` / `warning-fg` / `danger-fg` / `info-fg` / `neutral-fg` | matching `-bg` | 6.62 / 6.90 / 6.74 / 7.69 / 8.12 | 4.5 |
| `line-control` (field borders) | `surface` | 3.64 | 3 (non-text) |
| `focus` | `surface` / `canvas` / `surface-sunken` | 5.14 / 4.84 / 4.66 | 3 (non-text) |
| `ink-disabled` | `surface` | 2.56 | exempt (inactive) |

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
| Fields | `ui/FormFields.tsx` | Labelled text, search and select fields; `error` sets `aria-invalid` and links the message with `aria-describedby`. |
| `DataTable` | `ui/DataTable.tsx` | Captioned table; horizontally scrollable region is keyboard-focusable. |
| `Pagination` | `ui/Pagination.tsx` | Previous/next with the visible range announced politely; boundary buttons stay focusable with `aria-disabled`. Client-side, over records already loaded: in API mode the Patients list loads every record `GET /patients` returns (the request is unpaged), so totals are the full list at load time. The count above a paginated table states matches ("24 patients", "7 of 24 patients match"), never that all are shown; a filter change returns to page 1, and a page beyond the end is clamped to the last page. |
| `Dialog`, `ConfirmDialog` | `ui/Dialog.tsx` | Native `<dialog>` with `showModal()`: inert background, Escape closes, focus returns to the opener. Confirmations are alert dialogs with focus on Cancel; the backdrop does not dismiss them. |
| States | `ui/States.tsx`, `auth/AccessDeniedState.tsx` | Loading (`role="status"`), skeleton, empty, error (`role="alert"`, retry) and access denied (who is signed in, their role, sign-out). |
| `PageHeader`, `PageActions` | `layout/PageHeader.tsx` | Page title, description and action region. |

## Verification

- **Automated, jsdom:** component tests for the dialogs, confirmation, pagination, drawer
  focus management, badges and page header, with axe checks (contrast excluded, because
  jsdom does not render). jsdom has no `showModal()`; `src/test/dialogStub.ts` provides only
  the open state and the close event, so modality and native Escape are not covered there.
- **Real browser (headless Chrome, synthetic data):** every page at 1440×900, 834×1112 and
  390×844 in demo mode, and API mode signed out, as an administrator and as a viewer against
  a synthetic stand-in API. Checks: axe (WCAG 2.0–2.2 A/AA tags, including contrast),
  horizontal overflow, CSP violations, console errors, and keyboard interaction for the skip
  link, drawer, rail tooltips and dialogs.
- **Not done:** screen-reader testing, testing with users, Windows High Contrast / forced
  colours, browser zoom and text-spacing overrides, and browsers other than Chrome. Automated
  checks find only part of WCAG; they do not establish conformance.

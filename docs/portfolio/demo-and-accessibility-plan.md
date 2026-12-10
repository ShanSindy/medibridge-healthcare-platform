# Demonstration and accessibility verification

The demonstration itself is in [demo-script.md](demo-script.md). This file records what has been checked for
accessibility and what is left for a person. The application is a demonstration with synthetic data. It is not a
certified medical product, not production-ready, and makes **no accessibility-conformance claim**.

## Checked by automation on 2026-12-09

Against the production build served by the container stack, with headless Chrome and, where noted, Edge:

| Check | Method | Result |
|---|---|---|
| Automated rules (WCAG 2.0 to 2.2, A and AA tags) | axe-core over every page and the main dialogs; light and dark themes at five widths (1440, tablet, 390, 320, 200% equivalent); system-dark theme in Edge at three widths | 172 page states, no violations |
| Reflow | page-level horizontal scroll and content past the right edge, same states | none |
| Real browser zoom 200% | browser zoom setting, not viewport emulation, eight pages | no horizontal scroll, no violations |
| Keyboard | real Tab, Shift+Tab, Enter and Escape key events: skip link, sign-in, navigation, a dialog, focus return, error summary | passed for the paths tried |
| Focus visibility and names | the 19 tab stops of the dashboard | each had a visible indicator and a name |
| Reduced motion | emulated preference | no element animated or transitioned for more than 50 ms |
| Visual review of screenshots | by the same automation | found two defects that the rules above missed, both fixed: the month calendar clipped day counts below about 390 px, and appointment dates omitted the year |

Automated rules find only a subset of problems, and a script following chosen paths is not a person using the
application.

## Not done: needs a person

| Check | Method |
|---|---|
| Screen reader: sign in, patient search, appointment edit, the conflict message | NVDA with a desktop browser; VoiceOver with Safari if available |
| Keyboard only, every task, judged for usability (order, effort, orientation) | manual |
| Zoom to 400%, and text-spacing overrides | manual |
| Forced colours / high contrast | operating-system setting |
| Firefox, Safari, a physical phone and tablet with touch | manual |
| Contrast of non-text elements and states, judged by eye | manual |

Record per check: date, tool and version, browser, result, and defects with steps. Describe only checked items as
verified, as "checked with X on date", and never as "WCAG conformant" unless a qualified person has completed a
conformance evaluation.

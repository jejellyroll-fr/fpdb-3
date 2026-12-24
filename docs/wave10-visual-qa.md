# Wave 10 visual QA

Real Qt Research windows were exercised offscreen with an isolated database and
anonymized fixture data. The test matrix covers English and French, light and
dark themes, 640 and 1280 pixel widths, and resizing from 1600 to 640 pixels.
The focused Research visual suite passed 9 tests on the PR base. The broader
Research and HUD Qt selection passed 94 tests before the final filter fix.

## Observed behavior

| Screen and scenario | Evidence | Result |
| --- | --- | --- |
| French decision summary, before and after | Private local captures `summary-fr-before.png` and `summary-fr-after.png` | Column clipping reproduced and corrected |
| French dark compact player/opponent matrix | Private local capture `matrix-fr-dark-compact.png` | Rule version readable, horizontal scrolling available |
| English light rates | Private local capture `rates-en-light.png` | Zero, unknown and unsupported states visually distinct |
| Filter and sort, then open a hand | Qt interaction test | Selected hand remains the navigation target |
| Native HUD on a live table | No live client used | Not verified |
| Physical displays and other operating systems | No corresponding visual capture | Not verified |

The captures are retained in the private campaign artifacts and are excluded
from Git. The review inspected the full frames. The tests cover deterministic
layout and interaction, while the screenshots cover only the states shown.
No live poker client or personal database was used.

## Audit and contract

The bounded `qa.py audit` did not pass globally. It opened 839 surface variants
and reached 764 interaction states. 76 variants remained unopened, including
timeouts, launch failures and unreachable states. The audit reported 1,227 new
findings and 4,831 known findings. `qa.py coverage --audit` classified 67
surfaces, including two with no audit or behavioral coverage. The live HUD, native fonts and
other operating systems remain unverified. Offscreen results do not certify
physical displays.

The replay contract passed 36 cases with no violations. The related behavior
suite passed 84 tests. No reference mockup was available for that contract.

The Research table initially clipped the elapsed-time label at desktop width.
The apparent low contrast came from the clipped, antialiased edge of the label.
The results pane now reserves more width and permits horizontal scrolling.
A focused Qt test covers the label bounds in both themes. A subsequent targeted
audit opened four English and French theme variants, reached eight states and
reported no new widget defects. The audit does not establish contrast for every
screen or theme.

## Reproduction

Run `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -m qt -q tests/qt/test_wave8_draw_visual.py`
in an isolated test environment. See [the non-regression report](wave10-nonregression.md)
for the benchmark and coverage limits.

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
The broader visual audit and replay contract are reported separately when
available. No live poker client or personal database was used.

## Reproduction

Run `QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -m qt -q tests/qt/test_wave8_draw_visual.py`
in an isolated test environment. See [the non-regression report](wave10-nonregression.md)
for the benchmark and coverage limits.

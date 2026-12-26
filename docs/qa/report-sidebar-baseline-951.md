# Report sidebar baseline for #951

The original probe on 8d508d551569d7a7eb497f8884b7ec09487faf68 used macOS,
Python 3.12, PySide6 6.11.1, offscreen Qt, simulated DPR 2 and the dynamic spacing proxy.
The table counts dimension mismatches and, separately, horizontal scrolling across
the three requested window sizes. Each cell covers three observations.
The 288 keys cover eight views, two themes, three densities and two text scales.

| View | Theme | Text | Compact dimensions / scroll | Standard dimensions / scroll | Comfortable dimensions / scroll |
| --- | --- | --- | --- | --- | --- |
| session viewer | dark_teal.xml | 100% | 2 / 0 | 2 / 0 | 2 / 0 |
| session viewer | dark_teal.xml | 125% | 2 / 0 | 2 / 0 | 2 / 0 |
| session viewer | light_teal.xml | 100% | 2 / 0 | 2 / 0 | 2 / 0 |
| session viewer | light_teal.xml | 125% | 2 / 0 | 2 / 0 | 2 / 0 |
| ring player stats | dark_teal.xml | 100% | 0 / 0 | 0 / 0 | 0 / 0 |
| ring player stats | dark_teal.xml | 125% | 3 / 0 | 3 / 0 | 3 / 0 |
| ring player stats | light_teal.xml | 100% | 0 / 0 | 0 / 0 | 0 / 0 |
| ring player stats | light_teal.xml | 125% | 3 / 0 | 3 / 0 | 3 / 0 |
| tournament player stats | dark_teal.xml | 100% | 0 / 0 | 1 / 0 | 1 / 0 |
| tournament player stats | dark_teal.xml | 125% | 1 / 0 | 1 / 0 | 1 / 0 |
| tournament player stats | light_teal.xml | 100% | 1 / 0 | 1 / 0 | 1 / 0 |
| tournament player stats | light_teal.xml | 125% | 1 / 0 | 1 / 0 | 1 / 0 |
| hand viewer | dark_teal.xml | 100% | 0 / 3 | 0 / 3 | 0 / 3 |
| hand viewer | dark_teal.xml | 125% | 0 / 3 | 0 / 3 | 0 / 3 |
| hand viewer | light_teal.xml | 100% | 0 / 3 | 0 / 3 | 0 / 3 |
| hand viewer | light_teal.xml | 125% | 0 / 3 | 0 / 3 | 0 / 3 |

The other four views had no dimension mismatch or horizontal scrolling in this pass.
Session summary width, the Ring statistics width hint at 125%, and the tournament
statistics card strip caused reproducible layout constraints. The Hand Viewer
advanced filters caused horizontal overflow. These are separate measurements.
The default-theme difference in the original twelve tests depends on the platform
style and font metrics. The macOS run had six failures and six passes, compared
with five historical Linux failures. The underlying layout failures remain actionable.
The instrumented and isolated protocols can differ at the first Tournament Player
Stats reduction. A later successful resize does not replace that first measurement.

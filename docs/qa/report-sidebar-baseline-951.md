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
The macOS run of the original twelve tests had six failures and six passes,
compared with five historical Linux failures. Platform style and font metrics
may contribute to the difference, but the cause of the one-test discrepancy was
not established. The reproduced layout failures remain actionable.
The instrumented and isolated protocols can differ at the first Tournament Player
Stats reduction. A later successful resize does not replace that first measurement.

## Classification

The table above groups the measurements by view, theme, text scale and density.
Each nonzero group is classified below. The counts for dimensions and scrolling
are independent and should not be added as distinct failing configurations.

| View and affected settings | Classification | Reason |
| --- | --- | --- |
| Session Viewer, both themes, all scales and densities | Reproducible layout defect | The summary imposed a minimum width that prevented the requested sidebar width. |
| Ring Player Stats, both themes, 125%, all densities | Reproducible layout defect | The minimum width hint exceeded the requested sidebar width at enlarged text size. |
| Tournament Player Stats, affected theme, scale and density cells above | Reproducible layout defect | The card strip constrained the first resize; the isolated resize sequence checks that first result. |
| Hand Viewer, both themes, all scales and densities | Reproducible layout defect | Advanced filter content forced horizontal scrolling and could hide the preset action. |
| Original default-theme case across platforms | Fixture portability | An unspecified Qt style and system fonts change the measured extent. The explicit-theme cases and geometry checks remain necessary. |

The twelve adapted original cases were also run on the baseline with macOS,
offscreen Qt and the default device pixel ratio. The three Hand Viewer cases
(default, dark and light) and three Session Viewer cases failed. The three
Tournament Hand Viewer and three Graph Viewer cases passed. Hand Viewer measured
63 px of overflow with the default theme and 122 px with each explicit theme.
Session Viewer measured sidebar widths of 277 px with the default theme and
288 px with each explicit theme, against 320 px requested. These measurements
use a different device pixel ratio from the table above.

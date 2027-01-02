# Mixed-game HUD and Study Explorer catalogue

In HUD Preferences, choose a variant under Available Stats, then double-click a
stat or drag it to the design. Select All stats to restore the full catalogue.
Only explicit additions change the profile. Remove the added cell to opt out.
Existing profiles and popup definitions are unchanged.

Study Explorer offers the same scalar definitions under the mixed-game question.
Each study fixes the exact variant and uses the definition's population and
numerator. Its Hands panel opens the existing offline hand list. These studies
do not offer Hold’em range grids or live recommendations.

| Variant | Available scalar definitions |
| --- | ---: |
| Seven Card Stud High | 3 |
| Stud Eight-or-Better | 3 |
| Razz | 3 |
| Five Card Stud | 3 |
| Deuce to Seven Triple Draw | 27 |
| Ace to Five Triple Draw | 27 |
| Badugi | 24 |
| Five Card Draw | 9 |
| Deuce to Seven Single Draw | 9 |
| Ace to Five Single Draw | 9 |
| Badacey | 27 |
| Badeucey | 27 |

Counts describe entries in the installed analytics registry with a matching
game scope and scalar format. They do not certify every room's hand histories.
Definitions and their sample thresholds remain in `analytics_definitions.d`.
For example, `pat_2` counts explicit stand-pat decisions among known second-draw
decisions. An incompatible rotation produces no value. Unknown draw counts are
excluded by the definition. Distribution and opponent matrices remain in
Research.

The synthetic two-hand Draw test compares the HUD and Study counts, verifies
four identical cell requests use one cold query and confirms a warm cache hit
without another query. Native room coverage, full-history latency and detailed
decision-level replay remain separate acceptance work for #1507.

## Native Qt scope check

On macOS Cocoa, the catalogue, editor-save and locale tests passed alongside
the scalar catalogue tests. The variant-switch test also checks that a Badugi
selection cannot be activated or dragged after switching to Five Card Draw.
Returning to Badugi requires an explicit selection. The search text survives
the switch. The French tooltip test checks the translated second-draw label.

Run the checks with

```sh
QT_QPA_PLATFORM=cocoa python -m pytest -o addopts= -q \
  tests/qt/test_mixed_game_catalog_widget_1507.py tests/test_mixed_game_catalog_1507.py
```

This verifies the native Qt controls on macOS. Windows and Linux visual
certification and full native room coverage remain open.

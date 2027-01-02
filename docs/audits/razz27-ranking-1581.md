# 2-7 Razz ranking verification

Tested source revision `e48b4aa451e385f9ab620549ff6a7c308ee01bcd` on
macOS arm64 with Python 3.11.16. The loaded `pokereval.PokerEval` object came
from pypoker-eval 1.3.6 at the pinned revision
`3824de2a2fb670a65bf29a560c20723cf24cb2bf`.

The explicit `razz_27`, `low_27` and `a5` capabilities report ranking support.
For each of five, six and seven cards, the test compares 250 seeded holdings
and two ace and flush controls with the independent local best-five evaluator.
It translates the independent key into the binding's packed rank format and
checks the exact value and ordering across holdings. Additional controls cover
eight-or-better qualification, Omaha board selection, high, ordinary Razz and
four-card Badugi. The native capability does not advertise 2-7 Razz equity
operations in this environment.

The following command passed 27 tests, including the existing lowball
vectors and SQL round-trip control with the external evaluator disabled.

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -o addopts= -q \
  tests/test_razz27_native_ranking_1581.py tests/test_lowball_value_1581.py \
  tests/test_lowball_sql_roundtrip_1581.py
```

This verifies the installed ranking API directly. It does not certify native
room histories for 2-7 Razz, 2-7 Razz equity, or every display route. The
application's lowball value path and financial records remain unchanged.

## Final-draw all-in controls · 1 January 2027

The final-draw EV path is tested with the pinned pypoker-eval 1.3.6 binding
on macOS ARM64, Python 3.12.14. The earlier ranking run used Python 3.11.16.
The loaded module was `pokereval.py` in the active environment’s site-packages,
with `PokerEval.ranking_capabilities()` reporting rank support for `low_27` and `a5`. A wheel and a seven-low exchange winners
between deuce-to-seven and ace-to-five. Both single and triple draw and both
player orders are checked. Unknown final cards and all-ins before the last
draw leave EV unset.

```sh
python -m pytest -q tests/test_lowball_draw_ev_1581.py
```

The final-draw tests also exercise real pot layers and independent ranking controls. This checks completed decisions only. It does not certify
equity before future draws or native room histories for 2-7 Razz.

## Scope and comparison

The preceding application baseline already routes completed draws to the
variant-specific equity evaluator. This change adds verification only.

| Variant | Baseline evidence | Added verification |
| --- | --- | --- |
| 2-7 single/triple draw | Completed-draw routing present | Seven-low wins over an ace-high straight-shaped holding; ace-high unpaired beats a pair in rank controls |
| A-5 single/triple draw | Completed-draw routing present | Wheel wins in both seats; nine-low evaluates without a qualifier |
| Stud8 / PLO8 | Existing qualified low route | Wheel qualifies, nine-low does not; Omaha uses two hole cards |
| Hold'em | Existing high route | Royal flush outranks a pair |
| Ordinary Razz | Existing A-5 route | Wheel rank agrees with A-5 |
| Badugi | Existing four-card route | Four distinct suits and ranks evaluate |

Earlier all-ins with future draws, incomplete showdown cards, and native
2-7 Razz equity remain unsupported by these controls. Native room histories
and all display routes are outside this verification. No historical database
was scanned. For #1457, stored pre-fix all-in EV rows for affected draw hands
may differ from a fresh calculation, while hands without eligible complete
showdowns cannot be reconstructed from these tests. Historical impact counts
and any repair require a separate authorized audit and repair process.

## Native-format synthetic replay and SQL · 2 January 2027

An independently written KingsClub-format 2-7 Razz hand exercises complete
and unrevealed holdings. The queen-low and seven-low results are checked
against the stored values and selected ranks. The tests verify the 90-unit
pot, equal 45-unit contributions, duplicate import, reconnect, and fresh
imports with the external evaluator enabled and disabled. SQLite, PostgreSQL,
MariaDB and MySQL passed on macOS ARM64.

The replay now highlights the selected five cards for a contested winner
with seven valid known cards. Incomplete holdings and uncontested awards do
not produce a calculated combination. Existing room descriptions take priority.
Stud completions also debit the correct increment in replay. The visual
review used private offscreen renders at 1100×700 and 640×480. Real-room
histories, native Windows rendering and 2-7 Razz equity remain unverified.

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -o addopts= -q \
  tests/test_kingsclub_razz27_display_1581.py tests/test_replay_hud_layout.py
```

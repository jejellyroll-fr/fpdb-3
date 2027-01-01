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
on macOS ARM64, Python 3.12.14. A wheel and a seven-low exchange winners
between deuce-to-seven and ace-to-five. Both single and triple draw and both
player orders are checked. Unknown final cards and all-ins before the last
draw leave EV unset.

```sh
python -m pytest -q tests/test_lowball_draw_ev_1581.py
```

Nine tests passed. This checks completed decisions only. It does not certify
equity before future draws or native room histories for 2-7 Razz.

# 2-7 Razz ranking verification

Tested source revision `e48b4aa451e385f9ab620549ff6a7c308ee01bcd` on
macOS arm64 with Python 3.11.16. The loaded `pokereval.PokerEval` object came
from pypoker-eval 1.3.6 at the pinned revision
`3824de2a2fb670a65bf29a560c20723cf24cb2bf`.

The explicit `razz_27` capability reports ranking support. For each of five,
six and seven cards, the test compares 250 seeded holdings and two ace and
flush controls with the independent local 2-7 best-five evaluator. It checks
the native best-five value and ordering across holdings. The native capability
does not advertise 2-7 Razz equity operations in this environment.

The following command passed 20 tests, including the existing lowball
vectors and SQL round-trip control with the external evaluator disabled.

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -o addopts= -q \
  tests/test_razz27_native_ranking_1581.py tests/test_lowball_value_1581.py \
  tests/test_lowball_sql_roundtrip_1581.py
```

This verifies the installed ranking API directly. It does not certify native
room histories for 2-7 Razz, 2-7 Razz equity, or every display route. The
application's lowball value path and financial records remain unchanged.

# Independent preflop betting-rights oracle

`tools.pt4_betting_oracle.reconstruct` takes initial stacks, a big blind,
and actions in independently established logical order. All amounts use exact
`Decimal`, integer, or decimal-string values. Floats are rejected. No FPDB
or PT4 statistical counters enter the calculation.
Amounts are limited to 18 integer and 12 fractional digits. Calculations
use a fixed 40-digit context, independent of the caller's Decimal precision.

```python
from tools.pt4_betting_oracle import Action, reconstruct

decisions = reconstruct(
    {"A": "100", "B": "40", "C": "100"},
    [Action("A", "raise", "30"), Action("B", "raise", "40"),
     Action("A", "call")],
    big_blind="10",
)
assert decisions[-1].reason == "NOT_REOPENED"
```

Forced `blind` amounts are live additions, while `ante` and `dead`
amounts reduce the stack without increasing the live contribution. Forced
posts precede voluntary actions. A `raise` or `bet` amount is the total
live preflop contribution, not the increment. A `call` may omit its
amount, or supply the resulting total live contribution. `fold` and `check`
have no amount. Each returned decision describes the state immediately
before the corresponding voluntary action. `call_price` is the amount due
and `payable_call` is capped by the remaining stack. `max_raise_to` is the
actor's stack-limited total, and `min_raise_to` is the full-raise threshold.
Use `can_raise`, `can_full_raise`, `can_short_all_in`, `reopened` and
`responsive_opponent` to determine whether those bounds are usable.

## Transition specification

The supported profile, `NLHE_CASH_CUMULATIVE`, starts with a nominal big-blind
price and minimum increment. A full raise updates the minimum increment to
the increase over the previous price. A short increase is legal only as an
all-in and leaves that increment unchanged. A player who has acted regains
raising rights when the cumulative increase since their last action reaches
the full increment recorded at that action. Players who have not acted retain
rights. A raise also requires chips beyond the call price and an opponent
able to contest an increase. Forced posts do not count as voluntary actions.
`raise_level` counts observed price increases, including short all-ins.
It is not a PT4 or FPDB statistical bet-level classification.

The profile follows the cumulative reopening convention described in
[Robert's Rules of Poker, no-limit rules](https://www.pagat.com/docs/RobsPkrRules11.pdf).
[PokerStars' rules](https://www.pokerstars.com/help/articles/poker-rules-master/229164/)
describe the minimum-raise and short-all-in distinction. These sources do not
establish every historical room's cash-game rules. A room, format and date
must be independently matched to this profile before certifying a decision.

## Scope and ambiguities

The caller must verify original action ordering, seat order, room rules,
initial stacks and the conversion from source amounts. This module does not
parse histories, validate seating order, infer missing posts or establish
statistical opportunity definitions. It does not model returned amounts,
side-pot settlement, straddles, limit or pot-limit rules, tournament rules,
or floor rulings. Reject unsupported inputs or retain an unresolved verdict
when these affect a decision. A short big blind uses the nominal bring-in.
Unknown profiles and inconsistent actions raise `ValueError`.

The hand-calculated tests cover full and short raises, cumulative reopening,
per-player reopening, stack boundaries, dead money, partial calls and lack of
a responsive opponent. Run `python -m pytest -q tests/test_pt4_betting_oracle.py`.

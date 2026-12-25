# Cash preflop fold to 3Bet

PT4 4.19.1 contains distinct definitions for the all-street “Fold to 3Bet”
and preflop-only “Fold to PF 3Bet”. The latter counts the preflop defense
action equal to F and the preflop 3Bet defense opportunity flag separately.
The generic statistic sums the corresponding indicators across four streets
and is outside this projection.

The experimental evaluator in `tools/pt4_fold_threebet_support.py` accepts
only the pinned stock definition resource and checks both component
expressions. It also checks the physical column types in a supplied catalog
and evaluates the two conditional counts without hiding nulls or events
without opportunities. It does not open a database or certify native rows.
The catalog check does not prove a live transaction, cohort identity,
uniqueness, or FPDB equivalence. A live integration must use the existing
read-only transaction and exact-cohort evidence gates, and compare rows by
player-hand before aggregation.

FPDB records fold-to-3Bet for the original aggressor facing a 3Bet. A
fold/call decision can exist without any legal 4Bet, for example when the
only opponent shoves. A later raise can change the decision being answered.
The flag alone does not establish PT4 decision attribution, reopening rights,
or treatment of short all-ins. See #1450, #1451 and #1453 for related
historical defects and distinctions. No production statistic is changed.


The guarded live comparison in `tools/pt4_wave19_fold.py` compares the
native event and opportunity independently against fresh disposable FPDB
imports. It reports directional counts by matched position, including SB
and BB separately. Per-player counts and row-level differences remain in a
new private file. Unknown values stay unknown. A directional mismatch is
not a proven cause. Native player-hand leaves do not identify individual
betting decisions, so causal attribution requires separate replay evidence.

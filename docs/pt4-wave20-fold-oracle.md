# Wave 20 Fold-to-3Bet synthetic contract probes

`tools/pt4_wave20_fold_oracle.py` evaluates normalized, ordered preflop
decisions using the independent betting-rights reconstruction. Its input must
include independently verified actor order, stacks, forced posts and applicable
rules. Mark incomplete or ambiguous sources `complete=False`. Invalid betting
sequences return `UNKNOWN`, with no projected flags. An empty reconstructed
decision list describes no observed qualifying response, and cannot establish
that a missing response was a negative event.

The probe selects the first response at the second raise level with a positive
call price. It records the actual action and rights separately. A short
all-in may permit a fold or call without permitting a further raise. A later
response to a third raise is excluded from the second-raise projection.
The betting oracle's raise levels count actual raises, including short raises.
Whether a room's statistic treats a short raise as a 3Bet requires separate
room-specific evidence. Synthetic results do not certify PT4 attribution.

## Proposed contracts

| Candidate | Scope | Status |
| --- | --- | --- |
| `fold_to_3bet_after_open` | Original raiser facing the second raise | Probe only; corresponds to the preflop intent of `f_3bet` |
| `fold_to_3bet_after_call` | Previously uninvested caller of the open facing the second raise | Probe only |
| `cold_fold_to_3bet` | Fold event within the preceding caller opportunity | Probe only |
| `fold_to_3bet_facing` | All observed active responses to the second raise | Probe only; includes forced-only and prior voluntary investment |
| `fold_to_3bet_pt4` | Requires a verified native definition and per-decision attribution | Uncertified, not implemented |

`f_3bet` reads `f3b_opp_0` and `f3b_0` through the preflop response
aggregator. `calc34BetStreet0` assigns `street0_FoldTo3BChance` and
`street0_FoldTo3BDone` to the first aggressor at the second raise level.
The separate squeeze-defense calculator covers the original raiser and
callers after a squeeze. These contracts remain unchanged. No public stat,
database column or migration is introduced by this probe.

The native player-hand flags cannot by themselves identify the action that
caused a Fold opportunity. In particular, a fold following an intervening
raise must be attributed using the action sequence and verified native
definition. Compare event and opportunity vectors independently and preserve
unknowns. Historical PT4 attribution remains outside this synthetic corpus.

The 20 requested scenarios are covered by the parametrized test and separate
rights and incomplete-source checks in `tests/test_pt4_wave20_fold_oracle.py`.
All amounts are synthetic exact integers and all player labels are fictitious.

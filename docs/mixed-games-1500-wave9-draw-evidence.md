# Wave 9 draw evidence and response contract

## Decision identity

`draw_evidence.resolve_hero_draw` and `resolve_opponent_draw` resolve a fact for a specific player and draw round. Source observations carry the action number and whether the action explicitly stands pat. The source must precede the decision. Counts must be integers within the variant's exchange limit. A discard of zero, a boolean, a missing count, or an observation from another round cannot establish PAT.

Two source events for the same player and round within the decision prefix are ambiguous, including identical counts. The resolver does not deduplicate events without proof of a shared source identity. A known decision action number is required to validate source precedence. Future source rows cannot change the earlier decision's evidence. Different rounds can be distinguished when the source event identifies the round. Older callers with only normalized projections are accepted only under the projection contract that zero means an explicit stand-pat event and the round is known. Duplicate projections remain ambiguous. Production reconstruction supplies source observations from the action prefix.

The opening metrics, observed responses and Research matrix use the same validated counts. The matrix may contain multiple opponent cells for one hero decision. A multiway decision is counted once in its summary. The ledger exposes source action numbers and reasons for unknown facts. The source database hand key remains separate from the displayed site hand number.

## Populations and rule versions

Bet Draw Advantage, Disadvantage, Equal Draw and Bet Pat vs Draw compare exact counts at a proven opening opportunity. D3 and D4 therefore remain distinct even when displayed in the same D3+ bucket. Fold vs Pat measures observed folds among responses to an explicit same-round PAT opening bet. Folds, calls and recorded raises remain in the population when the corresponding right is unknown. A response explicitly forbidden by the established rights is contradictory and stays unknown. The reference population has 40 folds, 40 calls and 20 raises, so its result is 40/100.

Fold vs Pat preserves missing, invalid and ambiguous draw evidence as distinct exclusion reasons. Each remains unknown for rate coverage.

Raise Pat vs Draw and Check-Raise Draw Disadvantage require proof of a legal raise opportunity before the action. An observed raise cannot establish that right for other decisions. A missing room profile leaves dependent rights unknown. A-5 does not inherit the 2-7 profile. This preserves the published Fold vs Pat definition under #1457, while #1548 and #1549 track room rules still requiring evidence. No historical counters are rewritten.

Regression coverage lives in `tests/test_wave9_draw_evidence.py`, `tests/test_wave9_fold_evidence.py` and `tests/test_wave9_research_reconciliation.py`. The original Wave 6–8 oracles remain in place. Synthetic ambiguity tests establish defensive behavior and do not certify room rules.

Fixed-limit ledger facts use canonical decimal strings so equivalent SQL values retain identical evidence across database column scales.

# Statistical decisions

The opt-in `fold_to_3bet_after_open` projection uses the existing
`PlayerSituation` labels and a matching `DecisionContext`. The situation
records the factual action prefix, player, street, aggression and response.
The context supplies supported legal rights, amounts and rule provenance.
The projection checks the shared hand, player, street and action identity,
variant and factual price/facing fields. Supply legal decisions keyed by
`(hand_id, player, street, street_action_index, action_no)` when calling
`decision_contexts`. The caller must bind the legal timeline to that exact
pre-action prefix. Matching fields alone cannot establish provenance.

An opener facing the third bet has an opportunity when the legal context
establishes that folding is available. The event is a fold in that opportunity.
A player may have a fold opportunity with no right to raise. Missing legal
evidence yields unknown values. Other roles and intervening fourth bets fall
outside this contract. The original source records remain accessible on the
result, including the independent raise-right field.

This is an opt-in view for decision analysis. It does not modify the historical
`f_3bet` statistic, persisted columns, aggregation, HUD or exports. It makes no
claim about PT4 attribution or native definitions. The current context can
carry unknown or unsupported legal rights. This first projection is limited to no-limit Hold’em. Other structures
return unknown. Supply a context from a supported betting timeline only. Future projections for squeeze, steal, check-raise,
Stud, Draw and pot-limit games require their own verified contracts and rules.

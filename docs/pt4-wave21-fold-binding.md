# Strict Fold decision binding

`fold_to_3bet_after_open_for_hand` is an opt-in projection for a single
normalized hand. It builds situations and legal contexts from the same
hand and action sequence. Supply legal timeline results keyed by
`(hand_id, player_id, street, street_action_index, action_no)` from that
same source snapshot. Legacy keys, unmatched keys and ambiguous decision
identities are rejected. Missing rights remain unknown.

The returned keys identify the pre-action prefix within that hand. Key
equality alone cannot establish that an independently supplied timeline
came from the same snapshot. The caller must establish that provenance.
No native PT4 player-hand flag is attributed to a decision by this helper.

The existing projection and historical `f_3bet` behavior remain unchanged.
No persisted counters, schema or HUD settings change. The projection retains
the existing no-limit Hold'em scope and does not require a legal raise to
record a legal fold opportunity.

## Source checks

The strict entry point checks raw action numbers before the legacy walker can
normalize them. Global numbers must be contiguous from one, as written by the
importer. Mapping keys must match the global action number. An optional
street action number must match the one-based index within its source street,
with forced posts on their own street. The ordered preflop prefix establishes
the number and identities of actual aggressors independently of `raiserCount`.
The opener must face the second raise, with matching situation labels and
counter evidence. A caller or an uninvolved defender is excluded.

An opener who already folded, went all-in or responded after opening cannot
respond again. The replay requires the ordinary small and live big blinds and
positive raise targets. A short blind may post its remaining stack when the
starting stack establishes the amount. Combined or dead blind posts are
rejected when the source cannot establish this sequence. A legal fold with a
known remaining stack requires chips.

Recorded `toCall` is payable cents, capped at the player's remaining stack.
The replay derives that stack from `startCash` and earlier contributions,
including forced posts and antes. The full outstanding price remains separate
from the payable amount. If a starting stack is unavailable, the replay
requires the uncapped price because it cannot establish a cap.

The supplied legal value is checked against the canonical key and any
identities and pre-action facts it carries. Parser row amounts are integer
cents. `BettingDecision.to_call` is the full price in decimal currency units,
while `DecisionContext.to_call` is payable cents. Available remaining stack,
live price and commitment facts are compared against the replayed prefix.
Minimal rights objects without
amounts remain supported. Rights must be strict booleans or unknown, and
provenance must be nonempty text when supplied. Missing provenance leaves
rights unknown.

When supplied, nested source identities are checked against the hand's room,
hand identifier, game, verified source seat, street and global action number.
Facing seat and source action are checked against the last raise in the prefix.
An identity that cannot be checked against the source is rejected.

These checks do not prove snapshot origin when the producer omits identity or
amount facts, or when different snapshots contain identical checked facts.
The producer remains responsible for supplying rights from the same snapshot
and for the correctness of its betting-rule calculation. Bet level and the
right to reopen betting are separate. A legal fold can count even when a
raise is unavailable.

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

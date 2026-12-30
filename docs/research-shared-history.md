# Shared history for Reverse HUD (#1690)

`research_shared_history` supplies post-session, read-only cash NLHE counts for
one verified Hero/opponent pair at one site. The caller must establish that both
identities are unambiguous. Unverified identities are refused. The Session Guard
checks that the session has ended and refuses reads if the check fails. The query checks both player sites
and the current hand's site, excludes sit-outs, and stops strictly before both
the requested cutoff and the current hand's start. Equal timestamps at the
cutoff are excluded. Late imports with an earlier start enter a new request.

The optional filters cover site, stakes, big blind, dealt seats, maximum seats,
date range and Hero's preflop position. The last 100, 500 or 1,000 window is
applied after intersecting the two players. Equal timestamps within a last-N
window use descending database ID as a stable selection tie-breaker, without
claiming a chronological order for those hands.

`shared_history` returns shared hands and separate VPIP/PFR event and opportunity
counts using the existing persisted flags. Missing or inconsistent flags are
counted as unknown. A zero denominator has no rate. `shared_hand_page` provides
bounded keyset pages and the first stored voluntary preflop action number where
available. A future report view can use that identity for replay navigation.
Pages are read afresh, so restart the report after source changes.

No live HUD, cache writes or UI initialization are involved. The caller remains
responsible for sample warnings and exact replay verification.
The synthetic tests cover overlapping cohorts, extra opponents, duplicate
action rows, site collisions, missing flags, late imports and timestamp ties.
The opt-in server tests require empty `fpdb_wave10_1690_*` databases.

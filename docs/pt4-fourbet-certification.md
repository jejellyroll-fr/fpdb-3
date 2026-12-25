# Experimental 4Bet+ comparison

The comparison accepts independently supplied observations keyed by opaque
player-hand and decision identities. It reports native, FPDB direct/cold union,
and independent observations separately. Unknown values stay unknown. A duplicate
decision is rejected. Player-hand aggregation uses three-valued OR, while
decision grain preserves repeated opportunities.

The FPDB union is a candidate projection only. Neither a matching fraction nor
this union establishes PT4 4Bet+ semantics. Direct, cold, squeeze, backraise,
and higher betting levels require source-specific definitions and independently
verified action histories. In particular, a legal raise is not automatically
a statistical 4Bet opportunity. The comparator does not read a database or
modify production counters. Bind all sources to the same cohort and snapshot
before use. Keep identity mappings private and never publish raw histories.

For independently keyed sources, `compare_sources` retains the union of
identities and reports source presence. A missing row is unknown, never false.
The input keys must already refer to the same snapshot, cohort and grain.
A native player-hand flag cannot establish which decision produced it.

`candidate_layer_union` can include direct and cold 4Bet, 5Bet, 6Bet and
7Bet+. It is a candidate union only. Missing layers make a negative result
unknown; a positive observation remains positive. Establish the native
definition and the interpretation of each layer independently before using
these results. Squeezes and backraises can overlap layers and must not be
added as disjoint events. Legal raise rights and statistical opportunity
definitions remain separate inputs.


## Historical impact and release guidance

The historical comparison reported 36/305 native and 29/282 for the FPDB
direct/cold candidate union. The 23 opportunity differences and seven event
differences remain subject to individual evidence review. These counts do not
establish an error in either implementation.

Keep the comparator experimental until the original decisions and native
definitions can be bound and reconciled. The fold-to-3Bet cases tracked in
#1450, #1451 and #1453 also require their own definition and action review.
A player may fold to a 3Bet even when a short stack prevents a 4Bet.


`summarize_bidirectional` counts BOTH, PT4_ONLY, FPDB_ONLY and NEITHER
separately for events and opportunities. It also reports UNKNOWN and
UNMATCHED rather than treating missing inputs as false, and counts direct/cold
overlap. The three input maps must share a verified snapshot and grain.
A missing source key is unmatched even if a positive union could be inferred.
The summary cannot establish native definitions or legal rights.

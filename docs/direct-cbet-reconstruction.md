# Direct C-bet response reconstruction

The read-only NLHE reconstruction records each direct response with its street
and the indices of the original wager and response. The first raise changes
the wager faced by later players. A later fold to that raise does not replace
an earlier call to the C-bet.

The projection contains the fold-to-C-bet chance and done fields and the
corresponding F/C/R/N action enum for flop, turn and river. The continuation
chain follows the previous street's aggressor. Delayed bets after a
checked-through street are outside this direct-response rule.

Comparison requires independent confirmation of source completeness and exact
player identities. Missing rows, inconsistent flags, unsupported actions and
unverified seats cannot produce a repair plan. The module does not write
historical rows or refresh caches.

Tests compare all 78 hands of the repository PokerStars fixture with the
existing statistics. Labelled cases cover multiway raises, calls followed by
folds, and intervening raises on the turn and river. Historical saved-row and
cache certification on each backend remains necessary before enabling repair.

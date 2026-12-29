# Opener four-bet reconstruction

The read-only NLHE reconstruction separates `street0_4BChance/Done` for the
original opener from `street0_C4BChance/Done` for other actors. A cold four-bet
must not be written into the opener fields. The comparison helper returns only
changes to the opener fields.

The calculation uses the pre-action betting timeline and stops at the next
aggressive action after the three-bet. Unknown reopening rules, unsupported
games and unverified seats cannot produce a repair plan. The caller must
independently verify source completeness and exact player identity.

Tests compare all 78 hands of the repository PokerStars fixture with the
existing statistics, plus labelled opener, cold four-bet and short/full
all-in cases. This does not certify historical database writes or caches.
Production repair remains disabled pending saved-row, clean-import, backend,
backup and recovery certification.

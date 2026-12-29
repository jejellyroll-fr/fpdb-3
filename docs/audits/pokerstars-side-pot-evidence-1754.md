# PokerStars side-pot evidence

The ordinary single-board cash export with explicit main and side pots is
checked before persistence. The action ledger already deducts returned bets.
The declared pot, independently reported awards, and explicitly stated rake
must balance in decimal amounts. Missing rake is accepted only when the
awards already account for the entire pot. No rake is inferred by subtraction.

The synthetic control in tests/fixtures/hands/pokerstars/holdem/side_pot_returned.txt
has net contributions of 8,000, 10,000 and 10,000 cents. The last seat receives
28,000 cents. The corresponding profits are -8,000, -10,000 and 18,000 cents.
The SQL regression checks rejection, a healthy retry, and a duplicate retry.
It also covers a valid hand on each side of an invalid hand.

## Format limits

- The explicit side-pot cash control and its mutations are covered by
  tests/test_pokerstars_side_pot_evidence_1754.py.
- WPN cash and tournament, PokerStars walk, tournament KO/PKO, and the
  missing-summary controls remain covered by
  tests/test_truncated_history_1754.py. The tested missing summaries are
  rejected. These controls do not establish recovery for arbitrary exports.
- The legacy walk with an excluded blind retains its existing handling.
  Disconnect evidence is covered separately by tests/test_wpn_disconnect_1747.py.
- Run-it-twice, cash-out, split-pot variants, common-money allocation and
  tournament exports are outside the new layer calculation. Existing handling
  remains in effect. Their independent certification is still required.

No existing database is repaired. Use a read-only diagnostic on a copy or
with a read-only account before planning any historical remediation.

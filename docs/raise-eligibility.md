# Pre-action raise eligibility

`fpdb_3_legacy.raise_eligibility` models a decision immediately before a
parsed action. `BettingDecision` carries the live call price, the price the
actor last faced, available check/call/fold/raise actions, responsive players,
and a reason code. The state advances through the already parsed hand in one
pass and reads no database rows per action.

The derived preflop and postflop 3-bet/4-bet calculators use this timeline when
the hand is no-limit Hold'em, each player has a parsed starting stack, forced
posts use an unambiguous tuple, and the action tuples use known parser shapes.
The timeline tracks folds, all-ins, live and dead posts, street commitments,
the last full raise, action reopening, and cumulative short all-ins. The
PokerStars fixtures `99000000001`, `99000000007`, and `99000000008` exercise a
shove with no responder, a short raise that does not reopen action, and an
unacted deep player who can still raise.

## Unsupported rules and inputs

- Fixed-limit raise caps are not modelled.
- Pot-limit raise sizing is not modelled.
- Side-pot-specific responder eligibility is not modelled. `responders` means
  players who have not folded or gone all-in; it does not certify that each can
  contest the same side pot as the actor.
- The legacy `both` blind tuple does not identify its live and dead portions.
  The timeline returns `unsupported_forced_post` instead of guessing.
- Straddles are currently unsupported because their nominal call price and
  reopening threshold vary by site. The timeline returns
  `unsupported_straddle_rules` instead of applying the big blind incorrectly.
- Sitting-out seats are excluded from responders unless the parsed hand shows
  that they actually participated (for example, through an action or a dealt
  card record).
- Unknown or malformed action tuple shapes return `unsupported_action_tuple`.
- Hands without parsed starting stacks or with another betting structure are
  explicitly unsupported by this timeline.

For an unsupported hand, the current derived-stat calculators retain their
legacy prefix-based eligibility path. That fallback is compatibility behavior,
not evidence that the unsupported rules are correctly classified. The issue
remains open until those rules have independent fixtures, the unsupported
cases have a deliberate consumer policy, and stored-row/rebuild evidence is
attached.

Fixed-limit hands keep the pre-existing raise-opportunity behavior in the
preflop and postflop fallback paths. The shared timeline does not apply its
no-limit full-raise threshold to fixed-limit action, where reopening follows a
different threshold.


## Explicit sizing comparisons

The incremental state accepts an opt-in PLO4 policy with an identifier, version
and source. It computes the maximum raise-to as the live price plus the pot
before the action plus the outstanding call, capped by the actor's stack.
The synthetic comparison in `tests/test_raise_sizing_1448.py` uses an explicitly
constructed test policy for pot sizing and cumulative full-increment reopening.
It checks 16, 19, 20 and 21
after an opening bet of 10, including the new full-raise increment at 21.
It also checks call-only stacks, short all-ins, the 25/26 pot boundary and
invariance of pre-action rights under different outcomes and later actions.

These checks do not enable PLO4 in the hand-history timeline or certify room
rules, fixed-limit caps, straddles or side-pot-specific eligibility. Existing
NLHE consumer behavior remains unchanged. Room-specific policy and stored
counter reconciliation remain separate work.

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


## Explicit PLO4 policy

`hand_decision_timeline` accepts a `PotLimitPolicy` for PLO4 only. The caller
must supply a verified policy identifier, version and source. Pot sizing is
computed from the action prefix, including prior streets, and capped by the
actor's stack. An observed wager exceeding the legal bound invalidates the
timeline. Reopening policy is separately selected and remains unverified by
default.

`calcCheckCallRaise` can consume that explicit policy for certification. The
normal import path does not select a PLO4 policy automatically. Synthetic
parser tests cover direct responses on flop, turn and river, an all-in caller,
short stacks, an intervening raise and an over-pot wager. Room-specific policy
and persisted-cache certification remain necessary before enabling it in
normal imports.

## NLHE comparison for #1605

The Stars fixture `cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt`
contains 78 hands, from `35824118297` through `35825214163` in file order.
Its SHA-256 is `1493d2c1615a93e5cc3dd0b7e468904afc49066d4124a3a739e723df790d0088`.
Running the check-raise calculator from commit
`77c3946e61585bc65f95cb197c76cefe84e0355f` and the current calculator with
the same current decision timeline gives 1,204 false/false, 45 true/false
and 2 true/true player-street pairs in both runs. There was no divergence in
this fixture. The comparison isolates attribution and does not certify
stored rows or consumers. The current counts are pinned in
`tests/test_nlhe_check_raise_comparison_1605.py`.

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

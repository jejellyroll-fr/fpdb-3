# Stud High fifth and seventh street observations

This slice projects canonical pre-action contexts and normalized action rows.
It uses the existing fixed-limit timeline for legal rights and requires the
caller to supply the applicable big bet in cents. It does not change the
database schema, existing HUD counters, or generic aggression statistics.

`stud_commit_5th` records a direct response to a full opening big bet on fifth.
Fold, call and raise remain separate choices. A later response to a raise is
not counted as another response to the opening bet. Public board state is
paired, unpaired or unknown for both the actor and bettor. Hidden cards and
future streets are never used. Calling carries no implication of showdown.

On seventh, unopened check/bet and facing fold/call/raise are separate
populations. A third-bet opportunity requires a verified full first raise and
the timeline's raise permission. Unknown rights and excluded opportunities
are counted separately. A shared seventh card is not a player's upcard.
Early all-in, missing seventh street and five-card Stud do not create seventh
decisions. Razz and Stud8 are excluded.

## Legacy comparison

`ffreq2` uses `foldToOtherRaisedStreet2 / otherRaisedStreet2`. The simple
heads-up fold and call fixtures match the new fold count and denominator.
Legacy flags are hand-level and do not identify the exact wager faced.
Repeated decisions and intervening raises require a separate population
comparison before equating the rates. No legacy counters are changed.

## Synthetic acceptance fixtures

`tests/test_stud_late_decisions_1503.py` exercises these expected and actual
counts using independently constructed hands.

| Fixture | Expected and observed |
| --- | --- |
| S14 fifth fold, call, raise | One direct response per hand, each with its own choice |
| S14 subsequent reraise and closing call | One first response, later actions excluded |
| Seventh bet, raise, third bet, fold | One opening bet, three responses, one legal third-bet opportunity |
| Seventh check then bet | Two unopened decisions, one response |
| Shared and private seventh | Public board state available for both |
| Fifth-street all-in | Zero seventh decisions |
| Missing rights or public cards | Unknown values retained |
| Five-card Stud, Razz, Stud8 | No Stud High observations |

The projector is available to analytics consumers. A HUD presentation and
native room-specific certification remain separate work.

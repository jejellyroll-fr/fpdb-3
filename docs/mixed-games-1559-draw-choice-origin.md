# Draw choice origin

## Contract

The observed exchange and its cause are separate facts. The existing draw
distribution, relative draw comparisons and Fold vs Pat use observed outcomes.
They do not require proof of a voluntary choice. A bare stand-pat action says
nothing about intent. A zero-valued discard without an explicit stand-pat
action remains unknown.

The optional `voluntary-pat-v1` contract counts one completed draw choice per
hand, player and draw round, within one variant and round. The numerator is a
proved manual stand pat. The denominator is all proved manual choices,
including positive exchanges. Automatic outcomes and unknown coverage are
reported separately. An empty denominator has no rate. Labels are
“Voluntary stand pat” and “Rester volontairement”.

`resolve_draw_choice` takes a `DrawObservationScope` identifying the database
hand and variant, and separately supplied, source-specific evidence. The caller
must construct the scope from the same reconstructed hand as the observations.
A mismatched hand or variant is rejected. Evidence must identify the
same hand, player, round and source action. A completed manual action can
establish voluntary origin. An explicit automatic pat can establish automatic
origin. A draw-specific timeout additionally requires a verified rule
matching the variant, source version and rule version. A preselection,
unrelated timeout, missing event, duplicate event, contradictory count or
unversioned source cannot establish intent. No future action is consulted.

## Source coverage

| Source | Observed outcome | Cause |
| --- | --- | --- |
| PokerStars five-card draw fixture, `tests/fixtures/hands/pokerstars/draw/5card_draw.txt` | Explicit stand pat and discard counts | Unknown in the stored action rows |
| KingsClub 37581342, `regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt` | Explicit stand pat and discard counts | Unknown in this historical export |
| Merge 33997611-33, `regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt` | Explicit XML DRAW counts, including zero | Unknown in this historical export |
| Phenom public samples examined for #1558 | Bare stand-pat and discard actions | No cause field established in the samples |

The [Phenom Draw rules](https://phenompoker.com/rules/draw/) describe a
stand pat on draw timeout. The rule alone cannot identify which exported
stand pats timed out. No production timeout rule or source adapter is
activated by this change. A native export with a draw-specific timeout or
manual-choice field, its version and matching room rules is needed to
certify a room. No claim is made about other exports or client versions.

Existing persisted actions remain unchanged. The optional evidence is
provided separately by a source adapter or an independently verified caller;
it is not stored in the existing schema. A future adapter that persists
cause must provide an additive, idempotent migration, mixed-version and
rebuild tests before exposing voluntary rates through Research or HUD.
Observed metrics continue to use their existing storage and definitions.

The caller can supply independently established round reach in
`DrawObservationScope.round_reached`. A missing event in a reached round
contributes unknown coverage. An unreached round contributes only to
`not_reached`, and an unestablished reach contributes only to
`reach_unknown`. Neither contributes a choice. Unsupported rounds and
variants are reported separately. An explicit draw observation establishes
that a draw occurred even when the player was already all-in.

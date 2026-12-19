# The visible prefix of a hand (#1113)

An exercise ends immediately before the decision a player is asked to make.
Everything the exercise shows -- text, images, interactive playback -- must come
from one cutoff, and nothing that only became known later may ride along.

`fpdb_3_legacy/replay_prefix.py` derives that content. Parent epic #1108, it
reuses the frame mapping of [the replay context contract](replay-context.md)
(#984) and the export allowlist of [the replay share export view](replay-share.md)
(#1111). It has no widget code and adds no second poker engine.

This is **not** the historical-statistics cutoff of
[point-in-time HUD statistics](replay-point-in-time.md) (#985): that one bounds
which *finished hands* a statistic may count; this one bounds which *content of
the replayed hand* an exercise may show.

## Playback position is not a truncation

Starting playback at a selected frame (#1109/#1154) navigates a whole hand: the
hand is untouched and every frame stays reachable. Truncating an exercise
derives new content. `decision_cutoff(hand, states, steps, frame_index)` maps
the selected frame to the action it waits for -- the cutoff action -- and
`PrefixHand(hand, cutoff)` builds the truncated hand. The mapping is refused
(`PrefixRefused`, with every reason) when the timeline cannot vouch for it:
steps out of sync with the states, an action count or order that disagrees with
the hand's stream, a frame that does not exist, or a frame that waits for no
action (the end of the hand, a run-out after the last action).

The cutoff record carries the action's **identity, never its content**: like
`NextAction`, the word, the amount and the all-in flag are absent -- they are
the future. Its `streets` field lists the phase markers the prefix reaches.

## What the prefix keeps, what it drops

| Kept | Dropped |
| --- | --- |
| actions before the cutoff action, numbered as `HandsActions` does | the cutoff action and everything after it |
| the streets the prefix reaches (phase markers), in street order | streets after the cutoff street |
| board cards of the kept streets (dealt at their opening) | future boards, run-out cards |
| the hero's own cards on the kept streets | opponents' down cards, draw replacements, showdown filings |
| opponents' face-up stud cards (canonical model of `replay_down_cards`) | opponents' hole cards in hold'em and draw |
| discards of the kept actions | discards of future actions |
| game, stakes, seats with starting stacks, room seed money | winners, returned bets, final pot, showdown, mucked cards |
| -- | insurance and splash payouts (`cashOutAmounts`, `splashWinnings`: result data paid at the end of the hand) |
| -- | a later run-it-twice flag (`runItTimes` is derived from the prefix's own streets, not copied) |
| -- | history text, hand id, site, table, time (private identifiers) |

Two rules deserve a note:

* **Draw streets file replacements and showdown holdings, dealt after the
  street's actions.** Their timing inside the street cannot be established from
  the hand model, so a draw prefix keeps hole cards only on the initial deal
  street -- fail closed, never a guess.
* **Card backs are not stored cards.** A renderer draws them from
  `replay_down_cards.down_card_slots`; the prefix stores no opponent down card
  at all, so no consumer can leak one by reading the object.

## One cutoff, three outputs

`prefix_view(hand, cutoff, options)` is the text path: the #1111 allowlisted
view of the prefix, which the encoders of `replay_share` take exactly as they
take a whole hand's. Image export (#1117) and the share dialog (#1118) consume
the same `PrefixHand`, so all three outputs show the same cutoff by
construction. The original hand is only read, never mutated, and two hands
identical through the decision but with different endings yield equal cutoff
records, equal prefixes and equal rendered text -- verified in
`tests/test_replay_prefix.py` against real parsed hands (hold'em, stud,
stud hi-lo, triple draw, all-in run-outs), including seeded timeline faults
that must be refused.

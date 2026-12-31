# The replay context contract (#984)

The dynamic replay HUD (#983) shows each player's historical tendencies for the
spot a Replayer frame is about. That needs a fact the Replayer never had to
state before: **which action of the hand a frame is waiting for, and what was
known at that moment**, with nothing that only became known later.

`fpdb_3_legacy/replay_context.py` states it. The module has no widget code and
adds no second poker engine. It reuses:

| Piece | Comes from |
| --- | --- |
| Frame → action mapping | the Replayer's own timeline (`GuiReplayer._build_replay_model`), which stamps a `ReplayStep` on every state |
| Action numbering | `DerivedStats.assembleHandsActions`, the same `actionNo` / `streetActionNo` stored in `HandsActions` |
| Decision context | the canonical `PlayerSituation` (#294), derived by `action_events` (#293) and `player_situations` |
| Panel-resolver view | `HudSituationContext.from_situation` (dynamic panels) |
| Table (board, pot, stacks) | the frame's own replay state (`TableState`) |

## Mapping to persisted `HandsSituations` rows (#1389)

There is a direct identity mapping, but the replay context does **not** read
these rows today:

| Replay identity | Persisted identity | Mapping |
| --- | --- | --- |
| Loaded hand | `HandsSituations.handId` | `Hand.handid_selected` / `Hands.id` |
| Next action actor | `HandsSituations.playerId` | `HandsActions.playerId`, resolved through `HandsPlayers` |
| `ReplayStep.actions_applied` | `HandsActions.actionNo` and `HandsSituations.actionNo` | `actionNo` is 1-based: the next action is the stream item at index `actions_applied`, with `actionNo = actions_applied + 1`; the last action already shown has `actionNo = actions_applied`. |
| Street / action at the replay step | `HandsActions.street`, `actionNo` | Taken from the same action stream used to construct the replay model. A street-opening step has no new `HandsActions` identity. |

The stored row key is `(handId, playerId, actionNo)`. `actionNo` is 1-based and
hand-global, and also appears in `HandsActions`; `playerId` must match the actor of that
action. `situationVersion` is the extractor version
`EXTRACTOR_VERSIONS["situations"]`. It identifies the derivation algorithm; it
is not a revision of the hand's action stream and does not by itself prove
that a row still describes the current imported actions.

`ReplayContexts` currently builds its action stream from the loaded hand and
derives each pre-action situation from that prefix. It makes no
`HandsSituations` query. The database round-trip tests prove that the loaded
hand produces the same contexts as the parsed hand; they do not prove stored
situation rows are usable as a shortcut.

A future stored-row fast path must fail closed unless all of these are proven
for the selected action: the context is a decision (not a forced post or draw),
exactly one row matches hand, actor and `actionNo`, the row has the current
situation extractor version, its source hand/actions are known fresh, and its
pre-action facts agree with the canonical prefix derivation. Missing,
duplicate, stale, wrong-actor or mismatched rows must fall back to prefix
derivation (or an explicit unknown when derivation is unavailable). Tied
replay frames do not create duplicate situations: the phase-opening frame is
the unique pre-action frame for that next action.

## The Replayer's timeline

`_build_replay_model` builds one replay state per step:

* a **phase** step that opens a street (or a group of parallel bomb-pot streets);
* one **action** step per action, in the order `HandsActions` numbers them;
* one **end** step: pots pushed, uncalled bets returned.

Each step carries `actions_applied`, the number of actions already shown. So
frame `i` means "after N actions", and the next action is `actionNo` N+1. The
Replayer used to read the action shown off the `justacted` flag. That flag
cannot be used for this: the preflop phase-start state keeps the big blind's
flag, and the end state marks the winners "collected".

`ReplayModel.steps` holds the steps. `GuiReplayer.replay_context(frame_index=None)`
returns the context of a frame (by default the one on screen). The contexts of
a hand are derived lazily, once per frame, and cached, so forward, backward and
random seeking all return the same object. They are reset whenever a hand is
loaded, before the load can fail. No context is derived during painting.

## One frame: `ReplayContext`

| Field | Meaning |
| --- | --- |
| `version` | `REPLAY_CONTEXT_VERSION` (1) |
| `db_hand_id`, `site_hand_no` | the stored hand id (when loaded from the database) and the room's hand number |
| `frame_index` | the Replayer's slider value |
| `phase` | see below |
| `street` | the street the frame shows |
| `actions_applied` | actions the frame shows as taken |
| `last_action` | the action the frame shows just taken (post-action), or `None` |
| `next_action` | the action the frame waits for (pre-action), or `None` |
| `board` | `((street, cards), ...)`: only the streets the frame has rendered |
| `pot` | cents committed so far, plus room money, minus uncalled bets already handed back |
| `seats` | one `SeatContext` per player: seat, position code, hero flag, status, stack and committed (cents) |
| `history` | every action already shown, as `TakenAction` (word, amount in cents, all-in flag) |
| `decision` | the actor's pre-action `PlayerSituation`, or `None` |
| `hud` | the same as a `HudSituationContext`, or `None` |
| `diagnostics` | why something is unknown or refused |

`next_action` is an identity only: `action_no`, `street`, `street_index`
(-1 blinds and antes, 0 the first betting round, then 1, 2, ...),
`street_action_no`, `actor`, `seat` and `kind` (`forced`, `decision`, `draw`,
`other`). **The word, the amount and the all-in flag of the next action are
never exposed**: they are the future.

### Phases

| Phase | When | Decision context |
| --- | --- | --- |
| `pre_action` | the next replay step applies `next_action` | given for a `decision`, `None` for a forced post or a draw |
| `awaiting_street` | actions remain, but a street opens first | `None`: it would need cards the frame has not shown |
| `after_last_action` | every action is applied (last action, run-out) | `None` |
| `terminal` | the end-of-hand frame | `None` |
| `unavailable` | the timeline and the action stream disagree | nothing is asserted (no next or last action) |

**Ties.** The last action of a street and the next street's phase-start frame
show the same number of actions. Both name the same `next_action`, but only the
phase-start frame is `pre_action`. Every action has exactly one pre-action frame.

### Seats

`status` is `actor` (the seat whose decision is next, only in `pre_action`),
`in_hand`, `all_in` or `folded`. **Only the actor has a decision context**:
`context.hud_for(name)` returns `None` for every other seat. A HUD must not
apply the actor's context to the opponents. For them it shows the profile core
or an explicit "not acting" state.

## How the decision context is derived

1. The stream is cut before the decision. The `N` actions already taken stay,
   the decision itself is replaced by a neutral `checks` from the actor (any
   decision word gives the same pre-action facts; only forced words change the
   price), and the board keeps only the streets up to the decision's street.
   Showdown, collections and later streets are not in this truncated stream at all.
2. `DerivedStats.assembleHandsActions` and `enumerate_situations`, the import
   path's own code, derive the rows and the situation from it.
3. `pre_action_situation` blanks every field that encodes the choice
   (`response`, `is_all_in`, `pot_after`, `role`, `labels`, `primary`, `group`,
   the `enum_*` answers) and renames the situation through the rule table. Only
   *opportunity* labels remain (the rules with no `response` filter).
4. `hud_context` builds the resolver view without `action_taken` or `role`. A
   seat with no known position has `in_position` set to `None`, so a rule asking
   `in_position: false` cannot match an unknown.

The tests prove that this equals the full hand's canonical situation once the
choice is removed, for every decision of the corpus.

## Refusals and diagnostics

| Diagnostic | Meaning |
| --- | --- |
| `steps_out_of_sync`, `action_count_mismatch`, `action_order_mismatch` | the Replayer walked another stream than `HandsActions`: the whole hand is `unavailable` |
| `positions_unknown` | a player has no stored position: no resolver context |
| `variant_not_positional:<category>` | stud, razz, draw: the decision is derived with the game's own street names, but no hold'em positional context is invented (`hud` is `None`) |
| `multi_board` | actions on numbered or bomb-pot boards: no resolver context |
| `cap_known_from_hand` | a cap table outside ACR/WPN: the cap amount is read from the whole hand, so it could depend on a later action: no resolver context (`hud` is `None`) |
| `table_size_unknown` | a stored hand loaded without its `Gametypes.maxSeats`: `table_size` is 0 (unknown) |
| `awaiting_street`, `forced_action`, `draw_action_not_modelled`, `action_not_modelled`, `situation_not_derived` | why one frame has no decision context |

### Draw exchanges (#1617)

A Draw exchange keeps its own replay step and its `HandsActions` number, but it
is never a decision: the frame before an exchange has `next_action.kind ==
"draw"`, no `decision`, and `draw_action_not_modelled` stays in its
diagnostics, since no situation model exists for the choice of cards. What the
exchange showed is stated by `fpdb_3_legacy/replay_draw_exchanges.py`, outside
Qt, for the formats of `SUPPORTED_DRAW_FORMATS`, each with its hand size and
number of draws:

| category | game | cards | draws |
| --- | --- | --- | --- |
| `a5_3draw` | A-5 Triple Draw | 5 | 3 |
| `27_3draw` | 2-7 Triple Draw | 5 | 3 |
| `27_1draw` | 2-7 Single Draw | 5 | 1 |
| `badugi` | Badugi | 4 | 3 |

Any other Draw format (5 Card Draw, A-5 Single Draw, Badacey, Badeucey,
Drawmaha) keeps the plain replay, and `exchange_support()` names it
`unsupported_variant:<category>`. A hand with a draw in a round its format does
not have is not modelled either (`round_limit_exceeded:<category>`), and a
count larger than the hand is `unknown`.

| status | source | seat marker |
| --- | --- | --- |
| `pat` | an explicit `stands pat` | `PAT` |
| `draw` | a count above zero | `D<n>` |
| `recorded_zero` | a recorded draw of zero cards, no pat stated | `D0`, dashed |
| `unknown` | a draw whose count cannot be read | `D?`, dashed |
| `unrecorded` | a live player with no exchange in a round that was played | `D?`, dashed, shown once the round's exchange is over |

The marker lasts the round (through its betting) and is cleared when the next
round opens, on a fold and on the result frame. Discarded, kept and drawn
cards are read from the replay states, which already apply the card visibility
rules, so a later showdown cannot change an earlier exchange.

Run-it-twice is supported. The decisions all come before the runs, and the
run-out frames deal both boards with no decision pending. Open Face Chinese
replays have no context: `replay_context()` returns `None`.

## Known differences

* **Pot after an uncalled bet.** When a bet nobody could match in full is handed
  back as the next street opens, the Replayer's table returns it at once, but
  the event model (#293) keeps it in `potBefore` until the end of the hand.
  `ReplayContext.pot` is the table's pot. `decision.pot_before` is the
  canonical one. They differ by exactly the amount returned.
* **Table size of a stored hand.** `Hand.select` gives every hand loaded from
  the database ten seats. The Replayer reads the real size
  (`replayerTableSize`: `Gametypes.maxSeats`) and passes it to the contract.
* **`seats` means two things.** `HudSituationContext.seats` is the table size
  (`PlayerSituation.table_size`), while the query engine's `seats` filter is
  `Hands.seats`, the number of players seated.

## Not here (#985 and later)

* Statistics as of the replayed hand (strict before-time cutoff, sample sizes).
* Reading the stored `HandsSituations` rows instead of deriving them. That needs
  their freshness proven first (#305).
* The stack semantics audit (#968).
* Any drawing, profile selection or popup (#986, #987).

## Tests

`tests/test_replay_context.py` runs on every OS without a display. It uses the
analytics golden corpus and regression files: cash and tournament hold'em,
PLO and 5-card PLO, stud, razz, triple draw, all-in run-outs, uncalled bets,
walks, split pots and run-it-twice. It checks that:

* frames follow the `HandsActions` numbering, and each action has exactly one
  pre-action frame;
* every decision context equals the canonical situation with the choice removed;
* changing the chosen action, later actions, unseen cards or the result leaves
  every earlier frame identical;
* random seeking gives the same frames as sequential play;
* only the actor has a context;
* a hand imported into SQLite and loaded back gives the parsed hand's contexts.

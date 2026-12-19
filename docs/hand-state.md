# Postflop hand state: strength, draws, nutness, blockers (#302, #1059)

The analytics layers before this one describe the *action*: what happened
(#293), in what spot (#294), against what board (#295), for how much (#296).
This one describes the *hand*: what the player holding known cards had on
the street they acted — and it stores the answer, one row per classified
decision, so a population can be composed by strength instead of by frequency.

| Piece | Module | Stored as |
| --- | --- | --- |
| The classifier | `fpdb_3_legacy/hand_state.py` | — |
| Its four-card Omaha high rules | `fpdb_3_legacy/hand_state_omaha.py` | — |
| The engine's own features, typed | `fpdb_3_legacy/hand_state_native.py` | — |
| Its persistence | `fpdb_3_legacy/hand_state_store.py` | `HandStates` |
| Its composition | `fpdb_3_legacy/hand_state_composition.py` | — |
| Its CLI | `tools/hand_composition.py` | — |

```
uv run tools/hand_composition.py --dimension nutness --filter street=flop
uv run tools/hand_composition.py --dimension made_hand --as-of face_cbet --json
uv run tools/hand_composition.py --dimension draw --hands -        # the no-draw hands
uv run tools/hand_composition.py --dimensions
```

## The one rule this layer never breaks

**Unknown cards are never classified.** A hand history stores the cards of the
hero and of whoever reached a showdown; everyone else's are simply not in the
database. Those decisions get *no row at all* in `HandStates` — absence, not a
bucket — and the composition reports them as their own number:

```
Made hand composition: 35 classified decisions of 326 (10.7%), 291 not classified
```

Structural, not best-effort: `HandsPlayers.card1`… are zero for a player
who never showed, the classifier refuses a placeholder card, and no row is
written. An Omaha hand needs **all four** of its cards: a player who showed two
of them (PokerStars' `shows [Ah As]` on a four-card hand) has no row. Two
cards of four are not a hand, and an overpair read off them would be invented. A preflop decision has no row either — a hand state needs a board.
That is also why the `hand_state_known` filter is a `NULL` check and why a
composition of 26 flop decisions out of 56 says so. A decision in five- or
six-card Omaha or Hi/Lo has no row for the same structural reason: the
classifier does not read that game. "Without hand state" therefore means no
postflop board, unknown or partial cards, **or an unsupported game**; it is not
synonymous with "unknown cards".

## The classifier

`classify(hole_cards, board)` returns a frozen `HandState`: the street, the made
hand, its label, the pair detail, the draws, the nutness band and the blockers,
with the raw counts behind them. It refuses anything it cannot honestly
classify — fewer than three board cards, more than five, duplicate cards, a card
it cannot read, a hole-card count that is not the game's, or a game it does not
classify. `classify(hole, board, game="omahahi")` classifies four-card Omaha
high under its own rules ([below](#four-card-omaha-high-1059)); every other
game raises `UnsupportedGame` with its reason. `classify_known_cards(...)`
returns `None` for unknown cards instead, which is what the extractor uses.

The made hand comes from the project's own evaluator: `pokereval`
(`pypoker-eval`), the same library `equity` and `DerivedStats` use for all-in
equity, named through `Card.hands` and `Card.names`. There is deliberately no
second evaluator. When the native library cannot load, `classify` raises
`EvaluatorUnavailable` — deriving nothing is better than deriving something else.

### Made hand

`high_card`, `one_pair`, `two_pair`, `three_of_a_kind`, `straight`, `flush`,
`full_house`, `four_of_a_kind`, `straight_flush` — deterministic, because the
evaluator is. `made_hand_rank` is the position in that list.

### Pair detail

A pair's name is a statement about the board, so the board decides — and since
version 4 (#1059) Hold'em and Omaha answer with one vocabulary,
`hand_state.PAIR_DETAILS`:

* a hole card that pairs the board's **highest** rank is `top_pair`, its
  **second highest** is `second_pair`, anything below that is `low_pair`;
* a pocket pair above the whole board is an `overpair`, below it is an
  `underpair` — very different hands;
* holding the pocket pair that hits the board is a set, named for the rank's
  position: `top_set`, `middle_set` or `bottom_set`; holding the third card of
  a paired board is `trips`;
* with two pair, the higher pair decides `top_two`, the lower decides
  `bottom_two`, and a pair that is neither the board's highest nor its lowest
  is `middle_two` — named rather than folded into a band it does not belong
  to. The board's own pairs count: kings over an aces-and-kings board is top
  two just as much as ace-king is;
* a pair or trips the board holds **on its own** — no hole card in it — is
  `board_pair` or `board_trips`, which version 3 left `NULL`. `NULL` there means
  "no pair detail to give", and that was not true of those hands.

A made hand with no pair detail at all (high card, straight, flush, quads) has
`NULL` — which the pair-detail dimension reports as a category of its own.

### Draws

Read off the ranks and suits that are visible, and only on the street being
played: **nothing draws on the river**, and a backdoor needs two cards to come,
so it exists only on the flop.

| Draw | Definition |
| --- | --- |
| `flush_draw` | four cards of one suit are visible, at least one in the hole |
| `nut_flush_draw` | a flush draw holding the suit's **nut card**: its highest card not on the board (the king when the ace is on the board) |
| `backdoor_flush_draw` | on the flop, exactly three of one suit, at least one in the hole |
| `open_ended_straight_draw` | four consecutive ranks with **both** ends drawable |
| `gutshot` | exactly one rank completes a straight |
| `double_gutshot` | two or more completing ranks, without a live four-run |
| `backdoor_straight_draw` | on the flop, no draw yet but two ranks would complete a straight |
| `combo_draw` | a straight draw and a flush draw at once |

*Both ends* is what makes a draw open-ended rather than one-way: 8-9-T-J draws
to a seven or a queen; A-K-Q-J draws only to a ten and is a gutshot however
consecutive it looks. The low end of 2-3-4-5 is the ace, which plays there as it
does in a real wheel.

### Nutness

The bands are statements about **the hands an opponent can actually hold**, not
about a solver's range. On a board with `n` cards left over, every two-card
holding the deck allows is evaluated once (cached per board), and one player's
own two cards remove exactly 95 of them — so the denominator is the honest
C(47,2) = 1081 on a flop, 1035 on the turn, 990 on the river.

| Band | Definition |
| --- | --- |
| `nuts` | no available holding beats it |
| `near_nuts` | only the nuts beats it |
| `strong` | beats at least 90% of the available holdings |
| `medium` | beats at least 50% |
| `weak` | below that |

`nuts` and `near_nuts` are exact statements, and the raw `beats`/`holdings`
travel with every row, so a label can always be audited.

**Cost.** The per-board distribution is cached (`lru_cache(128)`), so a decision
costs ~0.2 ms once its board has been seen and ~1.1 ms when the board is new
(the 990–1176 evaluations). A board repeats across the players in a hand and
across hands on the same table, which is what makes the cache worth its
memory — a population of decisions is not paid for once per decision, and a
rebuild re-derives it per hand like every other subsystem.

Subtracting the player's own cards is not a detail: without it, quad aces on a
three-ace board came out as merely `strong`, because the best "opponent" hand the
evaluator could find was one holding the fourth ace — the one the player was
holding.

### Blockers

Each is a rule about the cards held, never about an opponent's range:

| Blocker | Rule |
| --- | --- |
| `nut_flush_blocker` | the **nut card** of a suit that has at least three cards visible, the hole's included |
| `straight_blocker` | a hole rank that would complete a straight for the board's own ranks (the board's outs) |
| `paired_board_blocker` | a hole card matching a rank the board has paired — the card that blocks their quads and full houses |
| `overcard_blocker` | a hole card above every board card |

A straight blocker needs a board that is four cards into a straight; a three-card
board is nobody's out, so nothing is blocked there.

**The nut card** of a suit is its highest card that is not on the board: the
ace, the king when the ace is on the board, the queen when both are, and so on
(#1075). It is the same `nut_flush_card(suit, board)` the Omaha classifier uses.
Only the **board** decides it, never the player's own hole cards: the board fixes
which card makes the best flush, and holding that card is what the draw and the
blocker are about. With `Kh Qh` on `Ah 7h 2c` the king is the nut card and
blocks; leaving the hole out as well would make the jack the "nut card", and the
held king would stop counting. A higher card of the suit in the player's own
hand never needs excluding either: that card is then the nut card, and the flag
fires on it.

## Four-card Omaha high (#1059)

`CLASSIFIED_GAMES` is `{"holdem", "omahahi"}`. An `omahahi` hand (four hole
cards, high only, under any betting structure) is classified with the same
vocabulary and stored in the same `HandStates` rows, under Omaha's rule:
**exactly two hole cards and exactly three board cards**. The Hold'em
classifier is never handed an Omaha hand, and an Omaha hand is never reduced to
its "best two cards".

### Refused, with the reason

| Game | Why it is not classified |
| --- | --- |
| `5_omahahi`, `6_omahahi` | not yet: each needs its own rule fixtures and a performance gate for its larger holding counts |
| `omahahilo`, `5_omaha8`, `6_omaha8`, `cour_hilo` | the low half is not evaluated, so describing the high half alone would misstate the hand |
| `cour_hi`, `fusion`, `aof_omaha` | a board card preflop, a hole-card count that changes by street, or no postflop decision |
| anything else | not a classified game |

`hand_state.unsupported_reason(game)` returns the sentence, and the Study
Explorer shows it on a disabled hand-strength panel. In the store, a stored
hand of a refused game simply has no row, like an unknown hand.

### What the evaluator gives, and what it does not

The made hand is `pokereval`'s: `best_hand("hi", hole, board)` with the hole
cards and the board passed **apart** applies the two-plus-three rule (passed
together, the same nine cards are read as Hold'em). Since poker-eval 1.3.6 that
call reports bad input instead of answering it -- wrong hole or board counts,
duplicates and placeholders all raise a `ValueError` (#618) -- so the module
validates first and never reaches it with a hand it cannot read. poker-eval's
typed Omaha features (`pe_hand_features.h`) are exposed in Python since 1.3.5
(`hand_features`, `hand_features_board`, `hand_features_batch`); this module
reads them through `hand_state_native.py` wherever the engine answers the
question, and still derives the answers for which the engine has no unique
stored mapping ([below](#where-fpdb-differs-from-the-native-features)). The draws and blockers
below follow the definitions of `hand_features.c`, checked field by field
against the 1.3.6 this tree pins (`tests/test_hand_state_native.py`), so the
differences are a list the tests assert rather than a note. Details and timings:
[EQUITY_ENGINE.md](EQUITY_ENGINE.md#omaha-high-hand-evaluation-what-the-binding-does-1059).

### Made hand and pair detail

The made hand names are Hold'em's. The pair detail reads only the **two hole
cards the best hand plays**: the other two do not play, so they make no set,
pair or two pair. A pair or trips the board holds on its own is the board's
hand and has no detail (`NULL`), as a board-forced pair has none in Hold'em. A
straight that needs fewer than two hole cards does not exist, and one suited
hole card on a four-flush board is not a flush.

#### The stored vocabulary, and which names are fpdb's

`hand_state_omaha.STORED_PAIR_DETAILS` is the stored vocabulary:
`NATIVE_DETAIL_TO_STORED` maps each of the engine's `pe_hf_detail_t` states onto
it, and `tests/test_hand_state_vocabulary_contract.py` is its contract.

| Name | Whose | The fact it names |
| --- | --- | --- |
| `top_pair`, `second_pair`, `low_pair` | the engine's | a hole card pairing the board's highest, its second-highest, or a rank below that |
| `overpair`, `underpair` | the engine's | a pocket pair above the board's highest rank, or below it |
| `top_set`, `middle_set`, `bottom_set` | the engine's | a pocket pair meeting the board, named for the rank's position |
| `trips` | the engine's | one hole card making trips with a pair on the board |
| `board_pair`, `board_trips` | the engine's | a pair or trips the board holds on its own |
| `top_two`, `middle_two`, `bottom_two` | **fpdb's** | two pair, by where the two pairs sit on the board |

**Why the three two-pair names stay.** The engine names one shape of two pair
and no other: `top_two_pair`, and only when both pairs are the board's top two
ranks held once each. Every other two pair is `DETAIL_NONE` to it. Adopting its
vocabulary verbatim would therefore put `NULL` on two-pair hands, and `NULL`
here means "no pair detail to give" — which is false of a hand that makes two
pair. Measured on 3 000 random PLO4 river decisions (`random.Random(1059)`,
board drawn first): 1 078 are two pair — 553 `top_two`, 256 `bottom_two`, 269
`middle_two` — which is 57 % of the 1 893 decisions that carry any pair detail
at all. `tests/test_hand_state_vocabulary_contract.py` pins the vocabulary, the
map and the reachability of every name; the derivation may answer with those
three names and no others, and the sweep fails if a fourth appears.

These are the stored names as of version 4: `hand_state.PAIR_DETAILS` is the
list, `hand_state_omaha.STORED_PAIR_DETAILS` is the same tuple, and both games
emit it — the [difference list](#where-fpdb-differs-from-the-native-features)
says what changed for the names version 3 used.

### Draws

Counted under the same rule, on the flop and turn only:

| Draw | Omaha definition |
| --- | --- |
| `flush_draw` | a **non-nut** flush draw: two hole and two board cards of one suit, without that suit's nut card |
| `nut_flush_draw` | a flush draw holding the suit's **nut card**: its highest card not on the board (the king when the ace is on the board) |
| `double_flush_draw` | flush draws in two suits at once |
| `backdoor_flush_draw` | on the flop, two hole cards and one board card of a suit, with no flush draw |
| `gutshot` | one rank completes a straight with some two hole and three board cards |
| `open_ended_straight_draw` | two ranks do |
| `wrap` | three or more ranks do |
| `backdoor_straight_draw` | on the flop, no straight draw, but two more board cards would make one |
| `redraw` | a made straight with a flush draw, or with ranks that make a higher straight (the straight draw keeps its name beside it) |
| `combo_draw` | a flush draw and an **open-ended or better** straight draw at once (a gutshot is not enough) |

Nothing draws once the hand is past a straight: a flush, a full house or
better has no draw. An out is a **rank**, and it counts only while a card of
it is unseen. Holding or seeing all four cards of a rank leaves nothing to
draw. Hold'em's
`double_gutshot` is not used for Omaha, where two completing ranks are
open-ended whatever their shape. `wrap`, `double_flush_draw` and `redraw` are
appended bits: no existing bit changed meaning.

### Nutness: every four-card holding, counted exactly

The denominator is **every four-card holding the board and the player's own
four cards leave**:

| Street | Holdings |
| --- | --- |
| flop | C(45,4) = 148,995 |
| turn | C(44,4) = 135,751 |
| river | C(43,4) = 123,410 |

An Omaha holding plays its best two cards, so it beats a hand exactly when one
of its six two-card pairs does. The value each two-card pair makes with three
board cards is computed once per board (1,176 pairs on a flop, about 1–3 ms).
It is cached for 16 boards: a board is about 135 KiB, and it repeats within a
hand far more than across hands. A hand's `beats` is the number of four-card
holdings whose six pairs are all below it: a four-clique count over those
pairs. The bands
mean what they mean in Hold'em. `nuts`: no holding is better. `near_nuts`:
every better holding has the best value any holding still reaches.
`strong`/`medium`/`weak` are the same percentiles. The counts match a
brute-force evaluation of every holding (`tests/test_hand_state_omaha.py`).

The engine's own `is_nuts` answers a **different, stricter question**: it
compares the hand with the best value any two unseen cards make, the player's
own four cards included, so a card the player holds still counts as a card that
beats them. It is never stored and never presented as nutness — there is no
column for it — and the only place it appears is
`tests/test_hand_state_native.py`, which uses it to show where the two questions
part. What the band, `beats` and `holdings` answer is the question the panels
ask: **of the N four-card holdings an opponent can hold**, with the player's own
cards removed, how many does this hand beat.

**Cost.** A decision costs a median 3.4–3.9 ms on a board already seen and
4.6–6.8 ms on a new one (flop to river). Hold'em's costs 0.2–1.1 ms. It is paid
at import, like every Hold'em state. The hero's four cards are always known, so
every hero postflop decision in an Omaha hand is classified: importing the
15-hand PLO test corpus took about 180–190 ms with hand states and 80–125 ms
without (19 rows).

### Blockers

Structural flags about the cards held. None of them is a removal effect on an
opponent's range, which needs a range this project does not have:

| Blocker | Omaha rule |
| --- | --- |
| `nut_flush_blocker` | the **nut card** of a suit that can still flush: three of it on the board, two with a card to come, or one on the flop with two to come |
| `nut_straight_blocker` | a hole rank that the best straight the board allows needs from the hole (the highest five-rank window with three or more board ranks; the ranks it lacks) |
| `paired_board_blocker` | a hole card of a rank the board has paired |
| `overcard_blocker` | a hole card above every board card |

Hold'em's `straight_blocker` (the board's own outs) is not used for Omaha.
`nut_straight_blocker` is an appended bit.

### Where fpdb differs from the native features

`hand_state_native.py` reads the engine's typed features as frozen records
(`BoardFeatures`, `HandFeatures`); `tests/test_hand_state_native.py` compares
that answer with the state the classifier stores, hand by hand, over a fixed
corpus, and **asserts the list of differences**: a difference that appears and
is not written here fails, and so does one written here that stops happening.

The classifier **reads** the engine for what the engine answers unambiguously:
the made hand and its value, the straight draws, `combo_draw`, `redraw`, three
of the four blockers, and the flush-draw states with a unique stored mapping.
`tests/test_hand_state_omaha_golden.py` records what it answered while it still
derived all of it, and asserts the same values come out hand for hand — a
provenance change, with no row and no version behind it.

The remaining derivations stay this module's, and each for a reason the engine
cannot meet:

| Kept here | Why |
| --- | --- |
| the `nut + double_flush_draw` flush-draw case | the engine reports **one** state, the best over the four suits, while a bit is stored per kind of draw. That aggregate state has two different stored answers, detailed below |
| `backdoor_straight_draw` | the engine has no flag for it |
| `overcard_blocker` | the engine's `top_card` bit is a card of the *top board rank*, a different rule |
| the pair detail and the nutness count | the engine's two-pair vocabulary and its `is_nuts` denominator are different questions ([above](#the-stored-vocabulary-and-which-names-are-fpdbs)) |

#### The flush-draw mapping and its explicit unsupported state

`hand_state_omaha.NATIVE_FLUSH_DRAW_BITS` covers every engine state with both
values of `double_flush_draw`. `native_flush_draws(features)` returns the
flush-related stored bits when that pair determines them, and raises
`UnsupportedFlushDraw` otherwise. It is a PLO4 mapping: five- and six-card
features are refused rather than presented as verified. The classifier applies
the usual river and made-hand gates around these bits.

| engine `flush_draw` | `double_flush_draw` | stored flush-related bits |
| --- | --- | --- |
| `none` | false | no bits |
| `none` | true | **unsupported** — refused, not read as “no draw” |
| `backdoor` | false | `backdoor_flush_draw` |
| `backdoor` | true | **unsupported** — refused, not read as a backdoor bit |
| `regular` | false | `flush_draw` |
| `regular` | true | `flush_draw`, `double_flush_draw` |
| `nut` | false | `nut_flush_draw` |
| `nut` | true | **unsupported** — the second suit's nutness is unknown |

`regular + double` is total: if the best state is `regular`, neither drawing
suit is a nut draw. `nut + double` is not: the engine says that one suit draws
to the nut and that another suit draws too, but not whether that second draw is
also to the nut. The following two hands make the difference concrete. Both
are on board `Kh 7s 2h 5s`, and both produce engine state `nut` with
`double_flush_draw=true`:

* `Ah 9h As Ts`: hearts and spades both hold their nut card, so fpdb stores
  `nut_flush_draw` and `double_flush_draw`.
* `Ah 9h Ts 3s`: hearts holds its nut card, but spades is an ordinary draw, so
  fpdb stores `flush_draw`, `nut_flush_draw` and `double_flush_draw`.

`tests/test_hand_state_flush_draw_mapping.py` asserts those literal Omaha
answers, the identical engine state, and the explicit refusal. The classifier
uses the mapping for every supported state and keeps `_suit_draws` as the
independent reference **only** for this reachable ambiguous state; it does not
invent a bit or silently drop `flush_draw`. The other unsupported flag
combinations are refused as well. This is a provenance and contract change, not
a draw-vocabulary migration: stored meanings and `EXTRACTOR_VERSIONS` stay
unchanged. Adopting the engine's “any flush draw” meaning instead would be a
separate versioned decision, because it changes every consumer of the bitmask.

**Version 4 moved the stored names onto the native ones.** Until then the two
vocabularies were different words for the same claim, and this table said so:

| native | what version 3 stored |
| --- | --- |
| `pair`, `trips`, `quads` | `one_pair`, `three_of_a_kind`, `four_of_a_kind` (the made hand: unchanged) |
| `underpair` | `pocket_pair_below_board` |
| `second_pair` | `middle_pair` |
| `low_pair` | `bottom_pair` — on a board of three distinct ranks only |
| `top_two_pair` | `top_two` |
| `top_set`, `middle_set`, `bottom_set` | `set` |
| `board_pair`, `board_trips` | *no detail* (`NULL`) |

Version 4 stores the left column, with one exception on each side: the two pair
names stay fpdb's (`top_two`, `middle_two`, `bottom_two`, see
[above](#the-stored-vocabulary-and-which-names-are-fpdbs)) and `top_two_pair`
is absorbed into `top_two`. Two of the moves were not a rename:

* **A pair below the board's second-highest rank.** The native `low_pair` is
  every rank under the second; version 3 called only the board's lowest
  "bottom" and everything between it and the top ``middle``. Over every
  unpaired board rank shape on every street with a single pair, 1 976 of 6 551
  shapes (30 %) moved from `middle_pair` to `low_pair` and 1 525 (23 %) kept
  the fact and changed its word to `second_pair`.
  `tests/test_hand_state_vocabulary_contract.py` records both numbers and
  `tests/test_hand_state_omaha_golden.py` replays the move one recorded
  version-3 name at a time.
* **The board's own pair and trips** were `NULL` and are `board_pair` and
  `board_trips` now: `NULL` in this dimension means "no pair detail to give",
  which was not true of a hand whose made hand is the board's pair.

**The version-4 rebuild re-derives every stored Hold'em row too.** The subsystem
carries one version, so `hand_strength` going from 3 to 4 re-derives Hold'em
hands as well as Omaha ones — and they change: `middle_pair` splits,
`bottom_pair` and `pocket_pair_below_board` are renamed, `set` becomes a
position, and a board-forced pair is named instead of left empty. Measured on a
20 031-hand Hold'em database (240 279 situations, 60 037 stored rows): 48.5 s
for the whole subsystem, 2.4 ms a hand, and a second run writes the same 60 037
rows again changed — so a 100 000-hand database is about four minutes and a
million-hand one about forty, which is a rebuild, not a reason to invent a
per-game version.
* **Two pair.** The native names only `top_two_pair`, and only when both pairs
  are the board's top two ranks held once each. Every other two pair is
  `DETAIL_NONE` to the engine, while fpdb names `top_two`, `middle_two` or
  `bottom_two` by where the pairs sit — so aces over a board that pairs is
  fpdb's `top_two` and the engine's "no detail".
* **Nutness.** The native `is_nuts` compares against the best value any two
  unseen cards make, the player's own cards included. fpdb's `nuts` asks
  whether any holding an opponent can *hold* is better, with the player's four
  cards removed. On `3d 2c 3s` with `3c 2d` the hand is threes full of deuces and
  holds the trey that quad threes would need, so fpdb says `nuts` and the native
  flag does not. The native flag is never the more generous of the two, so
  "the engine says nuts" implies "fpdb says nuts" and not the reverse; the
  engine has one flag where fpdb has five bands, and the band is fpdb's.
* **`backdoor_straight_draw`** and **`overcard_blocker`** are fpdb's own; the
  native features have neither. The native `top_card` blocker (a card of the
  *top board rank*, so top set or top pair) is a different rule from fpdb's
  `overcard_blocker` (a card above *every* board rank), and neither stands in
  for the other.
* **Units.** The native `straight_outs` counts unseen *cards*; fpdb's draw
  vocabulary counts *ranks*. One rule in two units: the test checks that the
  card count is the unseen cards of fpdb's ranks.

`is_nuts`, `nut_flush`, `straight_draw_to_nuts`, `made_value` and the whole
private structure (connectivity, rank gaps, the longest run, the suit shape) are
native and are **not stored**: `HandStates` describes a hand against a board,
and a column nothing reads is a second truth to keep in step.

#### The suit order the engine does not translate

`suit_count` and `nut_flush_card` are the board's only per-suit fields, and the
C layer fills them in its own suit order — `c, d, h, s` — while
`pokereval.card2string`, and so every card string in this project, reads the
same index as `h, d, c, s`. Measured on four thousand random boards, the
engine's `nut_flush_card` is right in `c, d, h, s` and wrong if `card2string`
names it: on `Ah Kh Qh` it answers `[12, 25, 35, 51]`, which is `Ac, Ad, Jh, As`
in that order — the jack of hearts, correctly, because the ace, king and queen
are on the board — and `Ah, Ad, Jc, As` if `card2string` is asked. The engine's
own unit test documents the same order in a comment (`# Ac, Ad, Ah, As` for
`[12, 25, 38, 51]`), so this is the API's convention and not a defect. The
adapter decodes it explicitly and `BoardFeatures.nut_flush_card(suit)` is the
accessor; it agrees with `hand_state.nut_flush_card` on every board.

#### Five and six cards stay gated

The engine answers four, five and six hole cards, and the adapter reads all
three — a batch of a board's hands is answered from one prepared board however
many hole cards each holds. `CLAIMED_HOLE_COUNTS` is `{4}`: nothing in the
store, the Study Explorer or a study may present a five- or six-card Omaha hand
until each has its own rule fixtures, production mapping/storage validation and
holding-count performance gate (#1059), and `classify` still refuses both games
with that reason. The [PLO5 slice-1 validation](hand-state-plo5-validation.md)
records independent fixtures and a measured projection, but deliberately does
not satisfy those remaining production gates or change this claim. PLO6 has no
such validation yet.

Both games find the nut card the same way, the suit's highest card not on the
board (#1075). Some names still mean different things in the two games, and
that is deliberate. Hold'em's `combo_draw` takes any straight draw. Hold'em's
`nut_flush_blocker` counts the hole's cards toward the three a live suit needs,
while Omaha's asks the board alone. That is why a composition never mixes the
two games ([below](#one-game-per-composition)).

### One game per composition

`HandStates` has no game column: the game is on `Gametypes`, through the hand.
A Hold'em top pair and an Omaha top pair are different hands, and their nutness
is counted over different holdings. So `compose` and `compose_hands` **refuse**
(`MixedVariants`) a population whose classified decisions span more than one
game, and say which games. Filter on `game` to answer. The research browser
and the Study Explorer show the refusal as the view's unavailable reason.

One classified game may be reported beside **unclassified** decisions from
other games, provided the report keeps the two populations distinct. Thus a
shared PLO4 + PLO5 study can show PLO4 categories while its coverage counts
every 4c and 5c decision: `classified` is the PLO4 subset, `total` is the whole
effective population, and the notes name the classified game and say that
unsupported variants are not reassigned. This is not cross-variant aggregation.
A population with two *classified* games is still refused, and a population
narrowed to PLO5/PLO6 alone has no available hand-strength panel.

### Version

`EXTRACTOR_VERSIONS["hand_strength"]` is **4**:

| Version | What changed | Which rows move |
| --- | --- | --- |
| 1 | the first postflop extractor | a database imported before it has no `HandStates` rows at all |
| 2 | four-card Omaha high, under its own rules (#1059) | an Omaha database rebuilt at version 1 has no Omaha rows |
| 3 | Hold'em's `nut_flush_draw` and `nut_flush_blocker` go to the suit's nut card, its highest card not on the board, instead of the ace alone (#1075) | a Hold'em row where a suit's ace is on the board |
| 4 | the stored pair-detail vocabulary is the evaluator's own (#1059) | **every** row: `middle_pair` splits into `second_pair` and `low_pair`, `bottom_pair` and `pocket_pair_below_board` are renamed, `set` becomes `top_set`/`middle_set`/`bottom_set`, and a board-forced pair or trips is named instead of `NULL` |

A database behind the current version is *stale*: **Database → Rebuild Analytics
Data** (or `tools/analytics_rebuild.py --subsystems hand_strength`) re-derives
it. The rebuild deletes and re-derives each hand's rows from
`HandsSituations`, so it never trusts a stored value; it is idempotent — a
second run writes the same rows again — which is what makes it safe to repeat
after an interruption (`tests/test_hand_state_vocabulary_v4.py`).

Reading the engine's typed features instead of deriving them was **not** a
version: the same values came out, so no row changed. The vocabulary was: it
renames stored `pairDetail` values, so it took version 4 and a rebuild of the
whole subsystem — every stored Hold'em row included, because the subsystem
carries one version.

## The table

`HandStates` — one row per classified decision, keyed `(handId, actionNo)` like
`HandsActions` and `HandsSituations`:

```
handId, playerId, actionNo, street, streetName,
madeHand, madeHandRank, madeHandLabel, pairDetail,
drawsMask, nutness, nutnessBeats, nutnessHoldings, blockersMask,
stateVersion
```

The draws and blockers are **bitmasks** with the vocabulary in
`hand_state.DRAW_BITS` / `BLOCKER_BITS`, for the same reason the board texture
flags are (#295): one flat column answers "any of these" and "all of these" with
the same portable `&`, and the filter and the composition read the same bits.
The cards are deliberately *not* copied into the table — the board is on the
situation row it joins to and the hole cards on `HandsPlayers`, and a second copy
is a second truth.

In the query engine (#297), all of it is filterable and groupable:

```
--filter nutness=near_nuts      --filter draw=flush_draw,combo_draw
--filter draw_all=flush_draw,gutshot   --filter draw_none=true
--filter made_hand=two_pair     --filter pair_detail=top_two
--group-by made_hand            --group-by nutness
```

`hand_state_known=true/false` is the classified / not-classified split, and the
two are a partition of the population. `draw_none` and `blocker_none` exist
because "no draw at all" is the population a share of *something* has to be
subtracted from, and computing it as "classified minus the flags" would subtract
a decision with two draws twice.

A flag name from the wrong vocabulary is refused: `--filter draw=rainbow` is an
error, because `rainbow` is a board flag and the bits of two vocabularies are not
the same bits.

## Composition

`compose(db, query, dimension)` groups the query's population by one dimension
and reports each category with its count and its share of the **classified**
population (basis points, like every frequency in these layers):

* **partition** dimensions (`made_hand`, `made_hand_rank`, `nutness`,
  `hand_state_street`) add up to the classified population, exactly — the
  rounding remainder is allocated so the shares sum to 10000 rather than 10001;
* **subset** (`pair_detail`) has a bucket that is a real answer, not a gap;
* **multi** (`draw`, `blocker`) counts a decision under every flag it has, so the
  rows *overlap*, the shares sum to well over 100%, and the report says so.

Every count comes from `run_query` with the engine's own filter, one per flag for
a multi dimension — so a category's drill-down hands are the decisions the row
counted, by construction. `compose_hands(db, dimension, key)` returns them.

The two denominators are deliberately different. A category's `share_bp` is its
decisions divided by **`classified`**; `coverage_bp` is `classified` divided by
**`total`**, the whole query population. The report states both counts and names
the classified game when unclassified decisions belong to another variant. If
`classified` is zero there are no category shares — an empty composition with
`0/N` coverage, never a set of invented 0% categories. The Study Explorer chart
likewise draws no bars for a zero-coverage comparison side.

## Consumers

* the research browser (#303) groups a population by these dimensions and drills
  into the hands;
* every shipped PLO postflop study has a **Hand strength (known cards)** panel
  with the same composition, coverage and source-hand drill-down; PLO5/PLO6-only
  populations remain explicitly unavailable (#1059);
* `tools/hand_composition.py` is the same answer from a shell;
* the classifier's API (`classify`, `classify_known_cards`, `categories()`,
  `draw_definitions()`) is what AutoNotes and hand review call — it is a pure
  function of the cards, with no database and no session behind it.

## What is deliberately not here

* **Any inference of unknown cards.** A range for a hand nobody showed is a
  model, and this layer states facts. That includes the hidden half of an
  Omaha hand that was only partly shown.
* **Five- and six-card Omaha, and every Hi/Lo game.** Refused with a reason
  until each has its own rule fixtures and performance gate (#1059).
* **Range-relative blocker effects.** The blocker flags are structural. "How
  much does this card reduce their nut combos" needs a weighted range with
  stated provenance (#1060).
* **Theoretical equity.** That is `equity`'s job; nutness here is a count of the
  hands the deck allows, not an equity calculation.
* **Multi-street state.** A row describes one street. A hand that was a draw on
  the flop and a pair on the river has two rows, and neither rewrites the other.

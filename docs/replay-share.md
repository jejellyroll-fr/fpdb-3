# The replay share export view (#1111)

Sharing a replay means handing a stranger a rendering of a hand. The risk is
not only what the renderer draws: it is everything that reaches the encoder. A
raw `Hand` carries the room's history text, the table name, the hand number,
the timestamp, notes, tags, HUD numbers and every hidden card, and any of them
can leak into a preview, a file, its metadata or its suggested filename.

`fpdb_3_legacy/replay_share.py` builds the export as an **allowlist**, parent
epic #1108, reusing the vocabulary of the #400 renderers
(`fpdb_3_legacy/hand_share.py`). It has no widget code and adds no second poker
engine.

## The allowlist

`build_export_view(hand, options)` reads a hand field by field and keeps only
what is public by construction:

| Kept | Never read into the view |
| --- | --- |
| game category, limit, stakes, table size, tournament flag | site, table name |
| seats: stable seat number, stack, position label | hand number, timestamps, import path |
| board cards, actions (word, amount, all-in), running pot | history text, tournament name/number |
| the hero's own cards (`hero_cards`, default on) | notes, tags, player history |
| tabled showdown cards and winnings (`results`, default on) | HUD numbers, panel rules, showdown free text |
| uncalled bets returned, total pot | hidden cards, mucked cards |

There is **no toggle** for what is never collected: names, identifiers, table,
time, notes, tags, HUD, player history and hidden cards cannot leak because
they are never read into the view.

## Stable seats, deterministic aliases

Players are keyed **internally by their seat number**, never by name, so two
players whose names look alike (a real "Hero", a real "Villain 1", non-ASCII
names) cannot collide. The `Hero` / `Villain N` aliases are display labels
assigned deterministically in **ascending seat order** — not action order — so
a seat keeps its alias however the hand plays. Winnings and returned bets are
keyed by seat too, which preserves pot ownership; seats are listed in ascending
seat order.

## Encoders take the view, never the hand

`render_export(view, format)` (text, markdown, bbcode), `export_view_to_json(view)`,
`export_metadata(view)` and `suggested_filename(view, extension)` accept **only**
a frozen `PublicHandView` of plain data (strings, decimals, tuples) and raise
`TypeError` for anything else. The suggested filename is a slug of public game
facts only (`replay-nl-holdem-6max.txt`), and the metadata carries no name, id,
table or time.

## Fail closed

`build_export_view` raises `ExportRefused` (a `ValueError` carrying every
`reason`) rather than guessing when a visibility rule is not modeled:

* an unsupported game base (only `hold`, `stud`, `draw` are modeled);
* a multi-board street (`FLOP1`…) or a run-it-twice hand;
* a hole-card entry whose (visible, down) structure cannot be established;
* an unknown action word, an action without a readable amount, an action or a
  collection naming an unseated player;
* duplicate or non-integer seat identifiers, duplicate player names;
* cash-out hands and splash-pot winnings;
* a **draw showdown** with `results` on: a draw history records discards and
  draws, not a final holding, so the tabled cards are refused rather than
  derived.

Two rules are deliberately stricter than the #400 renderers, and tested:

* **mucked cards are never public** — only `Hand.shown` cards are treated as
  tabled;
* **stud up cards follow the canonical down-slot model** (#1013,
  `replay_down_cards.down_card_slots`) instead of trusting a parser's open
  slot: five-card stud hides only the second-street hole card, so its FIFTH
  street is face up and stays public; seven-card stud hides the two
  third-street hole cards and the SEVENTH-street card, so SEVENTH contributes
  nothing even when a parser files the down card there (the PokerStars parser
  does for one player; the #400 renderer draws it). On mixed streets the
  face-up cards are the last recorded in deal order, so a parser that files
  down cards in the open slot beside the up card (iPoker does this for every
  non-hero) cannot leak them.

## Nothing local is mutated

The builder takes no configuration and writes nothing: the hand and the
desktop preferences are only read. The view is independent of any setting, and
building it twice yields the same frozen value.

## Limits

* No big-blind amount mode (the #400 `amounts="bb"` option is not ported).
* Courchevel's face-up first flop card is rendered with the flop street, not
  before the preflop betting.
* Consumers (PNG export #1117, dialog preview #1118, forum copy #1119, the
  decision cutoff #1113) are tracked by the parent epic; this issue delivers
  the sanitized view and its encoders.

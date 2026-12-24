# PHH import

[PHH (Poker Hand History)](https://phh.readthedocs.io) is a TOML interchange
format for poker hands, used by public hand datasets and by
[PokerKit](https://github.com/uoftcprg/pokerkit), its reference implementation.
fpdb imports PHH files as an **external format**
([#381](https://github.com/jejellyroll-fr/fpdb-3/issues/381), part of
[#380](https://github.com/jejellyroll-fr/fpdb-3/issues/380)):

- to use existing PHH datasets in fpdb (statistics, Hand Viewer, Replayer);
- to exercise fpdb's own hand, database and statistics pipeline independently
  of any room's text format;
- as a base for round-trip and cross-validation tests against PokerKit.

See [PHH export and semantic round trips](phh-interoperability.md) for the
lossless export mappings, CLI, and semantic diff API.

## What PHH is, and is not, in fpdb

A PHH hand is turned into fpdb's own model — `HoldemOmahaHand`, `StudHand` or
`DrawHand` — through the same `Hand.add*` calls a room parser makes, then
stored by the pipeline every hand goes through. PHH does **not** replace that
model, and the native room parsers keep their job: a PokerStars history is
still read by the PokerStars parser.

PHH hands are stored under a **`PHH` data source** (`Sites` id 150, code `PH`),
created in the database on first import. If id 150 already holds another source in a database, PHH files are refused (unsupported) rather than mixed with it. The database needs a site for every
hand and player; a dataset is not a poker room, so it gets none of a room's
configuration — no parser, no `supported_sites` entry, no HUD.

Once PHH hands are stored, the report filters (statistics, graphs, sessions, Hand
Viewer) offer the `PHH` source next to the configured rooms, with its players to
select: its configured hero aliases first, then the files' heroes (`_hero`), then
the most active, up to 50. A PHH player is resolved by exact name unless it is one
of those aliases (see *The PHH hero*).

## The PHH hero

A data source has no `screen_name`, so its hero is the list of names that are you
in its hands (#423). *Configure ▸ Site Settings ▸ Data Sources* edits it, and
it is stored as an optional element of the configuration (the shipped templates do
not carry it):

```xml
<data_sources>
    <data_source name="PHH">
        <hero_alias name="koko"/>
        <hero_alias name="koko76"/>
    </data_source>
</data_sources>
```

Those aliases are resolved exactly as a room's `<hero_alias>` entries are:

* `get_hero_aliases("PHH")` returns them, so `get_hero_player_ids("PHH")` reads
  every player among them that the database holds -- by exact name, as #417
  stores names.
* Selecting one of them selects them all: in the report filters, as selecting a
  room's alias does, and in the reports themselves -- graphs, sessions, opponents,
  tourney graph and statistics, ring statistics -- through
  `get_selected_player_ids`. Any other PHH player is still that player alone, by
  name.
* Without aliases a PHH hero is no one. The hero-flagged players a room falls back
  to are, for PHH, each file's own `_hero`, which are not one player, so they are
  never read as the hero.
* A **hero profile** may link a PHH name with a room's (`PokerStars:koko` and
  `PHH:koko`). The filters, the Hand Viewer and the reports listed above then read
  their hands as one player's, as for two rooms (#434): the reports read a profile's
  players on each of its sites still checked, through
  `Filters.get_selected_players`.

Only the hero is aliased, as in the native importers: an opponent written two ways
in a corpus is two players, here as on any room.

## Importing

- **Bulk Import** (and the command line, `GuiBulkImport.py -x -f <file|dir>`):
  `.phh` (one hand) and `.phhs` (several) files are recognised by their
  extension, in a file or anywhere in a directory, and never offered to the
  room detector. Each is recorded in the `Files` table by its whole path,
  `PHH/<path>` (past the 255 characters MySQL indexes, `PHH/<hash of the path>/<file name>`), never sharing the row of a room file named alike (`session.txt`) or of a
  PHH file of the same name in another directory.
- A `.phhs` file holds one hand per top-level table (`[1]`, `[2]`, `["session.1"]`, …); a dotted table (`[1.notes]`) is a sub-table of its hand; a name the file declares twice (`[1]` and `[1]`, or `[1]` and `["1"]`, or `[1]` and `["\u0031"]` -- spellings TOML reads as one key, a basic key's escapes decoded) is not a second hand, TOML refusing the repetition — it is *malformed*, and the hand the name first declared stands. A *literal* key (`['\u0031']`) has no escapes, so it is the six-character name it spells and not the key `1`. A line inside a multiline string (a note), an array or an inline table is never taken for a table -- a value that closes is text, whatever its lines look like -- unless that value is never closed: the hand is then malformed, and the hands it swallowed are read again from the first table header inside it. It is read
  **line by line, one hand at a time**, so a large dataset is never loaded
  whole. Files are read as UTF-8: in a `.phhs`, a line that is not makes only its hand malformed.

The import reports, per run, how many hands were **found**, **imported**,
**duplicates**, **partial**, **unsupported** and **malformed**, and how long it took — in the
Bulk Import completion message and on the command line, which also prints each
refusal with its file, line and hand. In the generic totals, partial hands
count as *partial*, unsupported hands as *skipped* and malformed hands as
*errors*.

A hand lost to a failure of fpdb or of its database is none of these: nothing
says its source is wrong. It is counted apart, as **failed in fpdb or its
database**, and among the *errors* of the totals; the log has the traceback, and
the import goes on with the next hand.

A hand is a duplicate when the same hand was imported before: its fpdb hand
number is a hash of its PHH content and of where it sits (the file's path and,
in a `.phhs`, its table), not the optional `hand` field. Two datasets that both
number their hands from 1 are never taken for each other, two hands that read
alike (anonymised, every card unknown) at two tables or in two files are both
kept, and importing a file again finds every hand a duplicate -- a copy moved
elsewhere is another file, its hands new ones. Every value is hashed with the
TOML type it was written as, so two hands that differ in the type of one field
— a date and the string that spells it — are two hands, not one.

## Tournament hands

PHH has no tournament identifier or buy-in fields. The optional `level` field
signals tournament play, but is not enough to safely invent an event identity.
When a file contains `level`, Bulk Import requires a sidecar named by replacing
the hand file's suffix with `.tournament.toml` (for example,
`hands.phhs` → `hands.tournament.toml`). The sidecar applies to every hand in
that file; split files that contain different tournaments.

```toml
[tournament]
number = "WSOP-2024-ME" # stable identifier unique within the PHH source
name = "Main Event"
buyin = 100
fee = 0
currency = "USD"
```

`number`, `buyin`, `fee`, and an ISO 4217 `currency` are required. Enter
`buyin` and `fee` in currency units (not cents); fpdb stores them as cents. The optional
`name` defaults to the PHH `event` value, then to the tournament number. The
PHH `level` is stored on the fpdb hand. The same context is available to direct
callers of `build_hand()` and `import_file()` through `PHHTournamentContext`.
Without a sidecar or explicit context, a hand with `level` is reported as
unsupported instead of being filed as cash. A file without `level` or a
sidecar remains a ring-game import. PHH `time_limit` and `time_banks` remain
type-checked but are not stored because fpdb has no corresponding hand fields.

## Capability matrix

| PHH | Name | fpdb game | Limit | Family |
| --- | --- | --- | --- | --- |
| `FT` | Fixed-limit Texas hold 'em | `holdem` | fl | hold |
| `NT` | No-limit Texas hold 'em | `holdem` | nl | hold |
| `NS` | No-limit short-deck hold 'em | `6_holdem` | nl | hold |
| `PO` | Pot-limit Omaha | `omahahi` | pl | hold |
| `FO/8` | Fixed-limit Omaha hi/lo | `omahahilo` | fl | hold |
| `F7S` | Fixed-limit seven card stud | `studhi` | fl | stud |
| `F7S/8` | Fixed-limit seven card stud hi/lo | `studhilo` | fl | stud |
| `FR` | Fixed-limit razz | `razz` | fl | stud |
| `N2L1D` | No-limit 2-7 single draw | `27_1draw` | nl | draw |
| `F2L3D` | Fixed-limit 2-7 triple draw | `27_3draw` | fl | draw |
| `FB` | Fixed-limit badugi | `badugi` | fl | draw |

Every PHH variant has a lossless fpdb mapping (`phh_import.GAMES`). Any other
`variant` — a string, PHH giving it as one, a value of another type being
**malformed** — is refused as **unsupported**, naming it: PHH has no OFC, Pineapple,
PLO5/PLO6, Drawmaha, Badacey/Badeucey or other fpdb game, and fpdb's support for
them is untouched — they keep their native parsers.

## The accepted subset

The import takes a **closed subset of PHH**. It is stated here so that what fpdb
does with a given file is decidable without reading the code:

- **Every field PHH defines has its TOML type checked, whether or not fpdb reads
  it.** `phh_import._FIELD_TYPES` is that table, `variant` aside: it is resolved
  into a game before a hand is built, so it is checked where it is resolved.
  `author`, `url`, `venue`, `address`, `postal_code`, `currency_symbol`,
  `hand`, `time_limit` and `time_banks` are read by nothing — fpdb stores no
  shot clock — but a value of another type is
  still a specification violation, and the hand is refused as *malformed* rather
  than stored with its `str()`. A numeric
  array is checked entry by entry for the same reason: `time_banks` is read by
  nothing and `finishing_stacks` is skipped whenever `winnings` is given, so an
  array whose reader does not run would otherwise carry a string entry past every
  check. Its **length** is checked in one place as well, once the player count is
  known: PHH gives `antes`, `blinds_or_straddles`, `winnings`, `finishing_stacks`
  and `time_banks` "length equal to the number of players", and without that check
  the two arrays whose reader does not run are the ones left free to hold the
  wrong number of entries — a broken hand stored, and counted as one that
  imported. A zone and an abbreviation are read for what they refuse even in a hand
  that gives no date, so leaving the date out is not a way past them.
- **A field PHH does not define is its user-defined space** (`_hero`, a note) and
  is left alone, whatever its type.
- **A player's name is identified the way fpdb's database identifies it**: whole
  and byte for byte, because `Players.name` carries an explicit binary collation
  on every backend (#417). `Alice`, `alice` and `Álice` are three players, and so
  are `Ø`/`O` and `ﬁn`/`fin`; so are `Alice😀` and `Alice😁`. The one character
  still read past is a trailing space: MySQL's `utf8mb4_bin` is `PAD SPACE`, so
  `Alice` and `Alice ` are one row there and one id out of `insertPlayer()`. The
  importer strips that one character (U+0020 — a trailing U+00A0, U+3000 or tab is
  compared) and refuses the pair — *unsupported* — rather than let MySQL merge
  them. It does so on PostgreSQL and SQLite too, where the space would be
  compared, so one hand is accepted or refused the same way on every backend.
  The same rule reads the players the database already holds: a hand naming
  `Alice ` after one that stored `Alice` is refused too, the index filing its
  actions and winnings under that player just the same.
  A name longer than the 32 characters `Players.name` holds is refused —
  *unsupported* — in every hand that gives it: fpdb would keep its first 32
  characters, and from those alone no later hand, in this import or the next, can
  tell the same player named again from a second player whose name only starts
  the same way. The name fpdb generates for an unnamed player is held to the same
  rule: it steps aside to `p1#2` rather than having the hand refused for a
  collision fpdb itself made.
- **PHH's field rules are read both ways round.** A family and a limit must carry
  the fields PHH gives them and no others: a bring-in is "mutually exclusive with
  blinds or straddles", `min_bet` "must never be specified in fixed-limit games",
  and `small_bet` and `big_bet` are "not a feature of pot-limit or no-limit
  games". A hand that states its stakes twice is refused rather than imported with
  the field nothing reads dropped in silence.
- **A refusal is named, never guessed**: *malformed* for a hand that breaks the
  format, *unsupported* for one fpdb cannot represent, *partial* for one that stops
  before it ends. Each carries its file, line and hand.
- **The limits at the end of this page are the boundary, not a backlog.** A file
  that needs one of them is refused rather than imported approximately.

## How a hand is read

| PHH | fpdb |
| --- | --- |
| `antes` | an `ante` post per player (heads-up, like the blinds, the first two are assigned in reverse) |
| `ante_trimming_status` | trimmed (#419), the antes are collected as PokerKit collects a street's bets: the largest is cut to the second largest, and the part nobody matched goes back (a lone big-blind ante goes back whole, which is why PokerKit asks for trimming off with big-blind antes). When the antes posted then differ -- a stack shorter than its ante -- they are booked as each player's own contribution instead of common money, so the side pots cut them as PokerKit does: the short player can win only what the others matched of their ante, an unmatched raise on top is returned before the pots are cut, and winnings beyond the pots a player is in are refused. With even antes, or untrimmed, the antes stay one pot every player still in can win (the two give the same pots then) |
| `blinds_or_straddles` | `small blind`, `big blind`, then `straddle`; only the last player posting is a `button blind` (short deck). Heads-up the first player posts the big blind and the second, who has the button, the small blind — PokerKit's convention. A blind posted all in for less sets the call at what it posted, as PokerKit plays it. The game's stakes are the small and big blind by position, never a straddle (half the big blind when there is no small one; the button blind when it is the only one) — a first blind with no big blind is refused, the first position being the small one, so nothing says what the big one is |
| `bring_in`, `pN pb` | a stud `bringin` on third street; the first `cbr` facing it, or made in its place, is a `completes` |
| `pN cbr X` | a bet when nothing is bet on the street, otherwise a raise **to** X (PHH's meaning) |
| `pN cc` | a check, or a call of what is owed — all in for less when the stack is short |
| `pN f` | a fold |
| `d dh pN cards` | hole cards, kept as soon as one is known (unknown ones stay blank): preflop in hold'em; per street in stud (third street: two down, one up; seventh: down); the deal and each draw in draw games |
| `d db cards` | the flop, turn and river |
| `pN sd [cards]` | in draw games, a discard (with the cards when known: each named card leaves the hand, each `??` one of its unknown cards) or standing pat; it opens the next draw, with or without betting in between (all-in runouts). A discarded card is out of play but not gone: it is dealt again only when the draw wants more cards than the stub still holds — the point at which PokerKit's simulation shuffles the discards into the stub — so a hand dealing back a card it discarded a moment ago, with the deck still full, is *malformed*. The whole pile returns to the stub at that point, and it is that pile the deal draws from: what a later draw of the same hand discards is out of play again, and dealing one of those straight back is *malformed* as before |
| `pN sm cards`, `pN sm -`, `pN sm` | shown cards (a partly shown hand keeps its known cards, the hero's too, and fills a `??` with the card the deal named; every card keeps the place it was dealt in, whatever order the show lists them in; fewer cards than dealt is a partial show, the rest unknown, as PokerKit plays a cash game; a show whose every card is unknown still marks the player as having shown — that is the fact PHH states and fpdb's reports read — with no cards placed for them); shown, the cards the deal already named; mucked, which forfeits any share of the pot -- only at the showdown or once nobody is left to bet (an all-in runout), and in draw games only after the last draw; a stud hand shown in a runout keeps the cards dealt to it afterwards |
| `players`, `seats`, `seat_count`, `table` / `event` | player names (for a name absent or empty, as PHH allows, `pN` -- or `pN#2`... when the file already uses that name or one the database folds onto it, so an unnamed player beside a supplied `P1` is `p1#2`), seats, table size (`seat_count`, which must hold every seat; else the highest seat), table name (`table`, even 0, else `event`, else the file name); absent `players` and `seats` are made up, given ones -- even empty -- need one entry per player |
| `currency` | the game's currency; `play` when absent (amounts are then chips) |
| `time`, `day`, `month`, `year`, `time_zone`, `time_zone_abbreviation` | the hand's start, converted to UTC; a partial date keeps every field it gives, each missing one being the epoch's (`year = 2009` alone is 2009-01-01, `month = 2` and `day = 3` alone 1970-02-03, a `time` alone that time on 1970-01-01); a time with no `time_zone` is UTC, unless the hand gives a full location (`city`, `region` and `country`), when it is refused; `time_zone_abbreviation` with a `time_zone` picks the repeated hour when summer time ends (`EST` or `EDT`); 1970-01-01 when PHH gives nothing, not even a time — the `time_zone` and `time_zone_abbreviation` it does give are still checked against that instant (a date or a time zone that does not exist, an abbreviation that is not the zone's, or one with no zone to read it in, is refused, dated or not) |
| `_hero` (user-defined) | the hero, when it is a string naming one of the players; otherwise the hand has none |
| `winnings` | what each player collected |
| `finishing_stacks` | when there are no `winnings`: what each player collected, worked out from the stacks |

Ordering and amounts are kept exactly; uncalled bets are returned — on any
street, even when the board runs out after an all-in — and side pots built by
fpdb's own pot calculation.

## Refused hands

A hand that cannot be imported reliably is refused with a reason, never
stored with invented values:

| Kind | When |
| --- | --- |
| unsupported | a variant with no fpdb mapping; a player name longer than the 32 characters fpdb stores of one (what is left of it could be another player's name as well, here or in a later import); two player names that differ only in a trailing run of spaces (`Alice` and `Alice ` are one row on MySQL, whose `utf8mb4_bin` is `PAD SPACE`, so both seats would be one player in the actions and the reports; the importer strips that one character and refuses the pair on every backend rather than merge them on one); a time in the hour repeated when summer time ends, with no `time_zone_abbreviation` to say which; a big blind whose half, standing for a missing small blind, is finer than a hundredth (0.005); fixed-limit bets whose big bet is not twice the small one (fpdb's game row stores the small bet as the big blind, the big bet as twice it); a fixed-limit table whose own big blind is not the small bet (the game row has one size, so the hand would be filed under one game row and post another's blind, grouping it with the wrong stakes and reading every blind-normalised statistic against them; a stud table has no blind to disagree with); a table that posts a small blind and no big blind (`blinds_or_straddles = [2, 0, 0]`, or `[2, 0]` heads-up: the first position is the small blind, so the lone entry says nothing about the big one, which is what the game row is filed under and what the hand's own post would have been measured against); an unknown starting stack (`null` or `inf`); a time zone where Python has no time-zone database to convert it; a `time_zone_abbreviation` without a `time_zone` (ambiguous: CST is America's or China's), other than UTC or GMT; a `time` with a full location (`city`, `region` and `country`) but no `time_zone` (PHH reads it as local to the location, which fpdb does not resolve); an amount finer than a hundredth (`0.005`), which fpdb's storage in hundredths would truncate; more than three board deals (run it twice); a shared stud card, dealt when the deck runs short (eight players on seventh street); a showdown with neither `winnings` nor `finishing_stacks` — fpdb does not pick winners itself |
| partial | the actions stop before the hand ends, as PHH allows (nothing dealt yet, a board not yet out, a last stud card or a draw replacement not dealt to every player, a street where a player who can still act has not had a turn) — decided from the actions, even when the file carries `winnings` or `finishing_stacks` so far: a hand without a final result is not stored, since it would bend every statistic it reached |
| malformed | a field of the wrong TOML type, whether fpdb reads it or not (*The accepted subset*), `variant` included -- read as a string before that table, since it is resolved into a mapping first (`variant = true` is a broken hand, not a game fpdb cannot hold); invalid TOML; a missing required field (per family, plus `min_bet` for no and pot limit, `small_bet` and `big_bet` for fixed limit) -- or a field of the other kind, one the family or the limit must not carry at all: `bring_in` beside blinds or straddles, `min_bet` in a fixed-limit hand, `small_bet` or `big_bet` in a no or pot limit one (*The accepted subset*); a bet size, bring-in or starting stack that is not positive; an amount written as a string (`"100"`: PHH's are TOML numbers); a card outside the variant's deck (2 to 5 in short deck); a street dealt before the previous one's betting is over (a flop before the big blind's option); an action out of turn in hold'em and draw games, or any action once a betting round is over; a starting hand of the wrong size (2 in hold'em, 4 in Omaha and badugi, 5 in 2-7); hole cards dealt twice, out of order (from the first player still in to the last) or not to everyone before the betting -- or an all-in runout -- begins, a draw's replacements included; a second bring-in, or a third street whose first action is neither the bring-in nor a completion (its player may not check or fold); a half-known card (`A?`, `?s`: PHH has only `??`); a card discarded twice, or a discard naming a card dealt to another player; a show that contradicts the deal (more cards than dealt, or a known card the deal did not give, beyond its unknown ones); a date or a time zone that does not exist (`2026-02-30`, `America/New_Yrok` -- checked even in an undated hand), a `currency` that is not an ISO 4217 code (one in use, or withdrawn since 1999 for older datasets: `ZZZ` is refused); a date field, `time` (a TOML local time: not a date-time, with or without an offset) or time-zone field of the wrong type; an abbreviation that is not the `time_zone`'s at that time (checked even in an undated hand, against the epoch); a wall time the clocks skip when summer time begins (`2026-03-08 02:30` in New York); a `seat_count` smaller than a seat; a known card dealt or shown twice (discards may come back, as a reshuffled stub does); winnings larger than the pot, or larger than the main and side pots a player is in -- one by one and together, so two short stacks share their main pot -- antes being common money every player still in can win (nothing for a folded player, or one who mucked); a stud street that moves on before every live player got its card; a draw that moves on before every live player stood pat or discarded, or replacements dealt before everyone has drawn or out of order; a street dealt once everyone but one player folded; arrays that do not have one value per player; a seat that is not a positive integer (`true` included); `players` that is not a list of names; an action by a folded or all-in player, or by a player who already acted with nothing changed since (stud, whose order is not checked otherwise); a show or muck before the showdown, by a folded player, or a second one by the same player; a bet or raise that does not exceed the current bet or the stack, or that the variant's limit does not allow (no limit: below the minimum bet or raise, the first raise to beat preflop being the largest blind or straddle; a raise by a player whom all-ins for less did not reopen the betting to -- several short all-ins that together make a full raise do reopen it, in fixed limit too (a full raise being the street's bet), and a completion reopens it to the bring-in and to whoever called the bring-in; a raise when every other player still in is all in; pot limit: above the pot; fixed limit: not the street's bet size, the big bet being allowed on fourth street only over an open pair in stud high (not stud hi/lo or razz), every raise after a big bet being a big bet too — all in for less is always allowed, the raise cap is not checked); a board of the wrong size; an unknown action, player or card; content before the first `[hand]` table of a `.phhs`, or a table of another hand inside one (`[2.notes]` under `[1]`); a hand the database refuses |

Only a hand where everyone folded to one player gets its winner without
`winnings` or `finishing_stacks`: the last player in takes the pot.

On fourth street in stud high, a big bet is accepted when a live player's
known upcards show a pair. If no live player's upcards show a pair but at least
one live player's upcards are unknown, either fixed-limit size is accepted:
the source does not let the importer verify the open-pair condition. This
accepts an unverifiable action; it does not establish that the room's rule was
met. For example, Everleaf histories omit upcards during play, so the importer
cannot verify the open-pair condition on its fourth-street bets. Known upcards
that rule out a pair still require the small bet. Stud hi/lo and razz never use
this exception.

`build_hand(document)` and `import_file(...)` use this controlled tolerance
by default. A built hand exposes its structured warning objects in
`_phh_diagnostics`; `PHHImportResult.diagnostics` collects those objects and
`accepted_with_warnings` counts affected hands. Dataset certification can call
`build_hand(document, strict_validation=True)` or
`import_file(..., strict_validation=True)` to refuse an unverifiable big bet.
That refusal includes `STUD_OPEN_PAIR_UNVERIFIABLE` and does not change the
action's amount, actor, or street. Corpus reporting has not yet been wired to
these diagnostics.

## Known limits

- Showdown results come from the file (`winnings` or `finishing_stacks`); fpdb
  does not evaluate hands to find the winners of a PHH showdown.
- PHH has no tournament identifier. A hand with `level` is refused unless its
  file has an explicit tournament sidecar; unmarked hands without a sidecar
  continue to import as ring games.
- The order of play is checked in hold'em and draw games; in stud it follows the
  best hand showing on each street, which would take evaluating the upcards, so
  only the end of each betting round is checked there.
- Hands are stored one at a time, each committed on its own.
- PHH is TOML, read with the standard library's `tomllib`.

## Player identity in the database

`Players.name` has compared byte for byte since #417: `sql_schema_player.py`
declares MySQL's `utf8mb4_bin`, PostgreSQL's `C` and SQLite's `BINARY`, and a
database created before that is migrated on its next connection
(`DatabaseSchemaMixin._ensure_players_name_collation`, under the same bounded lock
wait as every other migration). The column's collation is read first, so the
`ALTER` runs once and not on every connection; `DB_VERSION` is deliberately not
bumped, because that flag means "recreate the tables and reimport everything".

The migration is best-effort, like every other one that runs on connection: a
table lock it cannot take is logged and retried on the next connection. So the
importer does not take it on trust -- `import_file` asks
`players_name_compares_binary()` first, and while the column still folds case or
accents it refuses the *whole file* as unsupported, importing nothing rather
than filing two spellings in one player. Retrying is a reconnected database.
The MySQL connections both ask for `utf8mb4` for the same reason: the `utf8`
client character set is three bytes wide, so a name such as `Alice😀` would be
refused by the server before it reached the column that is declared to hold it.

Two things the migration does not do:

* **It does not split a player that was already merged.** Under the old
  collation `Alice` and `alice` were one row, and that row kept whichever spelling
  was stored first; the other is not recorded anywhere. Those players keep the
  merged statistics they have, and telling them apart again means re-importing the
  files that named both, if they still exist.
* **Reversing it is a statement, not a repair.** Dropping the `COLLATE` clause
  restores the server default without rewriting a row, but once two names the old
  collation folds have been stored, the reverse `ALTER` fails on the unique
  `(name, siteId)` index instead of merging them — which is the safe answer.

## Deferred to issues

The limits that need work are filed as issues rather than fixed one at a time
inside the importer. Each is a change of its own — a storage change, an
evaluation, or a UI path — and a PHH file that needs one is refused, not
imported approximately.

## Board-card support

* **A shared seventh stud card** (#420) is stored once on the board and included in each live
  player's effective hand.
* **Run it twice** (#421) is supported after an all-in when the remaining board actions describe
  exactly two complete runouts. Streets dealt before the all-in stay shared. The board actions
  follow PokerKit's run-major order (finish run one, then run two), and each later street is stored
  for its run; PHH has no action field that can distinguish a street-major ordering. PHH `winnings`
  and `finishing_stacks` remain whole-hand totals, and are not attributed to either run. Board-derived
  statistics and the hand viewers can read each run independently.

| What | Why it is not in the importer |
| --- | --- |
| **Tournament clock fields** | fpdb has no per-hand fields for PHH's `time_limit` or `time_banks`; they are type-checked and ignored. |
| **Betting-state parity with PokerKit** (#422) | The reopen rules after short all-ins cover the cases PokerKit plays; a full betting state machine, cross-checked against PokerKit, is a piece of work of its own — not one more guard in `_Builder`. The cross-validator it would be measured with is #385. |
| **A PHH writer** (#382) | fpdb reads PHH and never writes it: the round-trip the introduction mentions is one-way today. Filed with the export and round-trip work. |

## Tests and fixtures

`tests/fixtures/phh/` holds one hand per variant, plus the all-in and side-pot,
heads-up and split-pot cases, and PHH's own two example hands. They were played
through PokerKit, which supplied their results and every player's net result
(`pokerkit_results.json`); `tests/test_phh_import.py` checks fpdb's stored
result for each player against it. To regenerate them (PokerKit is not an fpdb
dependency):

```
uv run --no-project --with pokerkit python tools/phh_fixture_results.py
```

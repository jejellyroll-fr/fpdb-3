# Point-in-time HUD statistics

What the dynamic replayer HUD (#983) shows, how it is bounded, and what it cannot
say ([#985](https://github.com/jejellyroll-fr/fpdb-3/issues/985), implemented in
`fpdb_3_legacy/hud_point_in_time.py` -- the provider and its contract --
`fpdb_3_legacy/replay_population.py` for what a population is,
`fpdb_3_legacy/replay_population_sql.py` for how it is read, and
`fpdb_3_legacy/replay_stat_inventory.py` for which stats can be stated).

## The question

The Replayer shows a frame of a hand that was played in the past. Next to each
seat the HUD shows that player's tendencies **as they stood when the hand was
dealt** -- so every statistic answers:

> over the hands that player had finished *before* this hand started, what did
> they do?

Nothing after the hand may appear in the answer, and neither may the hand itself.

## Why the live HUD cache cannot answer it

`database_hud_stats.get_stats_from_hand` reads `HudCache`, one row per player,
game type and **day**, bounded by `styleKey > <floor>`. A floor excludes whole
days *before* a bound: everything from the replayed hand's own day is inside,
including the hands played after it. The floor is also computed from `now`
(`init_hud_stat_vars`), not from the hand on screen. And a day-granular rollup
cannot express a bound that falls inside a day at all.

So a point-in-time population is counted from the historical facts:
`HandsPlayers` for the per-hand-player flags, `HandsActions` and
`HandsSituations` for the decisions. `HudCache` is not read here, not even for the
days strictly before the cutoff -- two sources would eventually disagree about
the same day.

## The cutoff

The cutoff is the replayed hand's own `H.startTime`, and the population is the
hands whose `startTime` is **strictly before** it
([query engine](query-engine.md#the-cutoff-what-before-means)):

| Rule | Why |
| --- | --- |
| strict `<` | the hand at the instant, and every tie with it, is out: a tie cannot be ordered |
| the replayed hand excluded by `h.id <>` | a hand with an unknown or tied start time must not count itself |
| a `NULL` start time is out | `NULL < x` is not true, and an unknown time is not a time |
| never `Hands.id` | the id follows the order of **import**: a hand played yesterday but imported today has a higher id than this morning's |

An earlier hand imported later **does** join the reconstruction, and the result
says so (`population.label`, `population.coverage.late_hand_players`): the numbers
are what the stored history says *now*, with today's profile and rules -- not
what a HUD showed at that instant.

## The profile

The population is the one the HUD profile promises, in the same terms the live
aggregate uses:

* **identity**: a `(room, alias)` pair, not a bare screen name -- the same alias on
  two rooms is two people. The player id is used when the caller has it, which the
  Replayer always does.
* **comparable game**: same room, `type` (cash or tournament), `category`,
  `limitType` and **currency**, then a big-blind band from the profile's
  `agg_bb_mult`. The band is what the live aggregate compares; the currency is
  added because a total over two currencies is not a total. A hand reports its
  blind as money (`gametype['bb']`, `"1.00"`), while `Gametypes.bigBlind` -- the
  column the band filters on -- is that value in cents, so the spec converts with
  the same rule the hand persistence uses (`Hand.gametypeRow`). A fractional
  blind like `"0.50"` is 50 cents, not a parse error.
* **table size**: the profile's `seats_style` window (`A` every count, `C` a
  configured range, `E` this table's), from the HUD's own `_seat_bounds` rule.
* **blind level**: `blind_level=(low, high)` narrows the band further. fpdb stores
  the big blind on the game type, not per hand, so an MTT's blind is the game
  type's, not necessarily the level being replayed -- a caller that knows the level
  states it, and the value is reported with that caveat rather than guessed.
* **contextual filters**: the same filter vocabulary as the engine (`street`,
  `position`, `enum_key`, ...). A manual stat -- one that reads `HandsPlayers` --
  is reported **unsupported** under a context it cannot express, never silently
  widened back to the whole population.

## Intervals

Everything is anchored on the cutoff; nothing reads `now`. `[start, cutoff)`:

| Window | Interval | Meaning |
| --- | --- | --- |
| `A` | `(-∞, cutoff)` | every stored hand of the profile |
| `T` | `[poker_day_start(cutoff), cutoff)` | the poker day the cutoff falls in, so far |
| `S` | `[cutoff - 24h, cutoff)` | the session up to this frame |

**Session.** The live HUD defines a session as the hands of the last 24 hours
(`get_hand_1day_ago`: the newest hand played more than a day before the newest
one). The replayed window is the same 24 hours with its forward half removed: it
ends at the cutoff, so the session's later hands -- which are the ones a
point-in-time read must never see -- are outside it. A session totaling a
player's whole evening cannot leak into a frame from earlier that evening.

**Poker day.** `day_start` (HUD configuration) moves the day boundary the way
`hud_day.style_key` does, so a session that runs past midnight stays one day: with
`day_start = 6` the day opens at 06:00 local, and a hand played at 01:00 belongs
to the previous day's boundary, i.e. to the same session as the evening before.

The interval is returned with every result (`population.profile.start`,
`.end`, `.window`), so a small sample can be checked against the window it came
from. Its **start** is applied to both fact families -- as a `H.startTime >=`
condition on the manual aggregate and the coverage counts, and as the engine's
`date_from` filter on every contextual definition. A range only one family
honoured would make a session window mean two different populations inside one
result: the contextual value would keep counting the whole history while wearing
the window's label.

## What can and cannot be stated

| Family | Facts | Available when |
| --- | --- | --- |
| manual | `HandsPlayers` | hands were imported, even if the action stream was never saved, and the profile states no contextual filter |
| contextual | `HandsActions` + `HandsSituations` | the derived rows exist **and** are current (#305) |

Manual statistics are the numerator/denominator column pairs `HudCache` is a daily
rollup of and the aggregated HUD query sums -- `hands`, `vpip`, `pfr`, `three_bet`,
`fold_to_three_bet`, `cbet_flop`, `fold_to_cbet_flop`, `saw_flop`, `wtsd`,
`won_at_showdown`, `profit`, `all_in_ev`. Rates are basis points, floored exactly
as `analytics_query` floors a frequency, so the two families cannot differ by a
basis point.

Contextual statistics are the ungrouped definitions of the installed registry
(#306), user packs (#403) included: they run through the query engine, so a HUD
value and the same definition in a report are the same number by construction. A
grouped definition is listed as **unsupported** -- a cell shows one number.

Every value carries its state and a reason a caller can show:

| State | Meaning |
| --- | --- |
| `available` | a real value over a non-empty sample |
| `missing` | the population holds no such opportunity -- no value, never a zero |
| `stale` | the derived rows were written by other rules; rebuild before reading |
| `unsupported` | nothing computes this stat over this population |

`StatReading.value` is `None` whenever the state is not `available`; printing
`value or 0` reintroduces exactly the bug the field prevents.

## Cost

One call answers for a whole table, and the library never reads per frame:

| Statements | What |
| --- | --- |
| 1 | the database revision (newest `Hands.id`, hand count) |
| 1 | the manual aggregate for every seat at once (`GROUP BY hp.playerId`) |
| 1 | the hands and span of the population |
| 1 | the decisions of the population |
| 1 | the analytics lifecycle (#305) |
| 1 per contextual definition | one query per definition, grouped by player |

Measured with `tools/benchmark_hud_queries.py` (SQLite, 667 hands, 433 players,
194 tables, 7 repeats; the cases are `point_in_time_table` and
`point_in_time_cached`):

| Case | Statements | mean | p50 | p95 |
| --- | --- | --- | --- | --- |
| `point_in_time_table` | 6 | 1.90 ms | 1.40 ms | 3.87 ms |
| `point_in_time_cached` | 1 | 0.03 ms | 0.03 ms | 0.03 ms |
| `aggregated_per_hand` (live HUD, for comparison) | 1 | 1.95 ms | 1.71 ms | 2.92 ms |

A whole-table replay read costs about what one live per-hand read costs; the
cached path (same revision, same cutoff, same profile) costs a single indexed
aggregate. The results are cached in memory, keyed by the database's identity and
revision, the cutoff, the whole spec, the stats that were asked for and the
version of these rules -- the revision is part of the key, so an import (and a
late import above all) invalidates by construction. The requested names are in
the key too, because a result read for `('hands',)` holds no `vpip`: serving it
for a read that asked for `vpip` would report a stat nobody computed as
unsupported. Nothing is ever persisted.

## Tests

`tests/test_analytics_query_cutoff.py` (the compiler: strictness, every path,
composition, all three backends) and `tests/test_hud_point_in_time.py` (the
population: earlier/target/later hands on one day, out-of-order imports, ties,
target outcome changes, two rooms and one alias, currencies, cash and MTT, stake
and blind-level bands, table sizes, session and poker-day windows, reference
values, availability states, cache invalidation, round trips).

Which seeded faults those tests notice -- and the one rule that was carried for a
reason no test could state until the exercise asked for it -- is
[the certification of the cutoff](replay-cutoff-certification.md), with the matrix
in `tools/cutoff_mutation_check.py`.

## Where it is shown

The HUD on the Replayer's table keeps to the cutoff described here, with the
statistics and the query of the live HUD: see
[the HUD in the Replayer](replay-dynamic-hud.md)
([#986](https://github.com/jejellyroll-fr/fpdb-3/issues/986)). The provider on this
page is the one the cutoff's certification and the benchmarks run.

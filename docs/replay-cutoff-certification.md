# Certifying the historical cutoff

What is actually verified about the point-in-time reconstruction of the dynamic
HUD, by which test, and which seeded faults it notices
([#988](https://github.com/jejellyroll-fr/fpdb-3/issues/988)). This is the cutoff
half of that issue -- the temporal integrity of a replay frame. The fair-play
isolation, the benchmark budgets and the cross-platform sessions it also asks for
are listed at the end as not verified here, not implied.

The contract itself is in [point-in-time HUD statistics](replay-point-in-time.md)
and [the query engine's cutoff](query-engine.md#the-cutoff-what-before-means). This
page is the evidence, not a second specification.

## What a green suite cannot say

A suite pins the statements it knows about. It does not say what would happen if a
later composition step admitted the future, or if one of the five paths that must
carry the bound quietly stopped carrying it: every existing assertion still passes
while the number on screen becomes wrong. So the certification asks the opposite
question from a coverage report -- **which faults would go unnoticed?** -- and
answers it by seeding them.

`tools/cutoff_mutation_check.py` holds the matrix. Each entry is one way the
reconstruction could leak the future or lose eligible history, written as an exact
replacement on the shipped source; the tool asserts the anchor is still there,
applies it, runs the cutoff selection, and restores the file whatever happens.

```bash
python tools/cutoff_mutation_check.py --report /tmp/cutoff-matrix.md
```

It writes files, so it refuses a dirty tree: run it in a throwaway worktree, or
pass `--allow-dirty`. `tests/test_cutoff_mutation_anchors.py` reads the same table
and fails when an anchor stops matching the source, which is what keeps the matrix
from becoming a green run of tests that were never mutated.

## The matrix

Measured on `574e7deb5` (before the change below), selection
`tests/test_analytics_query_cutoff.py tests/test_hud_point_in_time.py
tests/test_analytics_profit.py tests/test_analytics_cache.py`: 165 passed
unmodified, then:

| mutation | fault | verdict | first test to fail |
| --- | --- | --- | --- |
| M1 | the bound admits the instant it excludes | killed | `test_the_bound_is_strict_on_every_backend[sqlite-?]` |
| M2 | an undated hand is admitted | killed | `test_a_widening_date_to_still_meets_the_bound` |
| M3 | the bound is compiled but never applied | killed | `test_the_bound_is_strict_on_every_backend[sqlite-?]` |
| M4 | a caller's own date filter cancels the bound | killed | `test_a_widening_date_to_still_meets_the_bound` |
| M5 | an import-order bound is accepted under a cutoff | killed | `test_an_import_order_bound_is_refused` |
| M6 | the money report covers every hand | killed | `test_the_profit_report_is_bounded` |
| M7 | the cache shares one entry across instants | killed | `test_the_cache_key_separates_the_cutoff_and_the_player` |
| M8 | the replayed hand is counted in its own population | killed | `test_the_replayed_hand_is_excluded_by_identity_when_the_bound_would_admit_it` |
| M9 | the executed bound admits the tie | killed | `test_only_the_hands_strictly_before_the_cutoff_are_counted` |
| M10 | the context window start is dropped | killed | `test_the_session_window_is_the_24_hours_before_the_cutoff` |

M1 and M3 are killed by eight and sixteen tests respectively, because the strict
statement is asserted for all three backends and for every compiled path. The
narrow ones are the interesting ones: M2's single killer is the composition test
that adds a widening `date_to` on top of a cutoff, and M5's is the refusal test
that pins "`Hands.id` is import order, not chronology".

## The survivor this exercise found

M8 survived the first run. Anchored on the hand's own `startTime`, "strictly
before the cutoff" already excludes the replayed hand, so the identity exclusion
(`h.id <> ?`) was **idle in every test**, and nothing described what it is for.
The rule is only load-bearing when the population is anchored *later* than the
hand's start -- a frame taken a few seconds into the hand -- where the bound
admits the hand and only its id keeps it out.

`TestThePopulation::test_the_replayed_hand_is_excluded_by_identity_when_the_bound_would_admit_it`
now states that case: with the cutoff five seconds after the hand's own start, the
hand is still out of its own population and the hand that ties with its start time
becomes visible. It fails on M8 and passes unmodified.

A survivor is a result, not a failure of the exercise: it says which rule was
carried for a reason no test could state, and it is recorded here rather than being
quietly deleted from the matrix.

## What each test file certifies

| file | what it holds |
| --- | --- |
| `tests/test_analytics_query_cutoff.py` | the compiler: the bound is strict on SQLite, PostgreSQL and MySQL; every compiled path (count, player money, drill-down ids, profit report) applies the identical condition in the same parameter position; composition cannot widen it (a `date_to` past the cutoff, an import-order bound is refused); provenance is `startTime` and an unknown provenance raises |
| `tests/test_hud_point_in_time.py` | the population: earlier, target and later hands on one day; a hand played first and imported last; a tie with the cutoff; the target hand excluded by identity; two rooms and one alias; two currencies; cash and tournament; stake and blind-level bands; table-size bands; the session window (24 h before) and the poker-day window; reference values against direct SQL; availability states (`AVAILABLE`, `MISSING`, `STALE`, `UNSUPPORTED`); cache key and invalidation; round trips |
| `tests/test_analytics_cutoff_database_integration.py` | the same promises executed on a live PostgreSQL and MySQL, on a corpus where each hand isolates one of them (target excluded by identity, a tie at the instant, a hand with no `startTime`, played first imported last), and the bounded report matching the same report bounded by explicit hand ids. Skips unless `FPDB_TEST_DATABASES` names the backend; a named-but-unreachable backend fails loudly |
| `tests/test_cutoff_mutation_anchors.py` | that the matrix above still describes the shipped code |

The multi-currency rule of the money figures is stated once in
`fpdb_3_legacy/graph_money.py` and certified by the report screens' own tests
(`tests/test_graph_money.py`, `tests/qt/test_graph_legend_currency.py`): a cutoff
population that mixes currencies must not add them, and it never did after #1106.

## Not verified here

- **PostgreSQL and MySQL, live.** The integration file executes on the
  `database-integration` job; locally only SQLite runs. The compiler assertions do
  run for all three backends, so a statement that is valid on one and not another
  is still caught -- execution is what is missing.
- **Linux, macOS and Windows sessions.** Everything above is headless. No native
  window, font or theme is part of this evidence.
- **The benchmark budgets.** [#680](https://github.com/jejellyroll-fr/fpdb-3/issues/680)'s
  instrumentation and the measured per-table cost of a point-in-time read are in
  the `benchmark_hud_queries` output, not here; no numerical budget is claimed by
  this page.
- **Fair-play isolation.** `tests/test_fair_play_guard.py` and
  [fair play](fair-play.md) hold that evidence; the replay services being
  unreachable from the live HUD process is not re-certified by the matrix above.
- **Every stat, every variant.** The inventory states which statistics can be
  answered from the historical facts and which are `UNSUPPORTED` with a reason
  ([what can and cannot be stated](replay-point-in-time.md#what-can-and-cannot-be-stated)).
  This page does not claim that every statistic of the HUD is reproducible, and no
  test here says so.

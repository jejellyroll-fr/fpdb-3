# Longitudinal performance windows (#1062, first tranche)

#1061 made it possible to take a population's aggregates out of the application
safely. #1062 asks what those aggregates mean *over time*: did realized results
change between two fixed windows, at which stakes was the volume played, and
how sure can anyone be of a bb/100 figure. `fpdb_3_legacy/research_longitudinal.py`
is the **descriptive** half of that question. It deliberately does not answer
the causal one -- nothing in it reads observed profit or rising stakes as
skill, coaching, or a recommendation to move up.

This is the **first tranche**. Follow-ups (not in this PR): dated stake-transition
events and time-series quotes, incremental watermarks, a versioned longitudinal
export format, the optional consented paired analysis, and any UI.

## Why this is not a second analytics engine

Every number comes from contracts that already exist:

| Need | Reused contract |
| --- | --- |
| Window bounds, cohort membership | the engine's `date_from` filter and strict `Cutoff` (#985) -- a hand sharing the bound's timestamp is outside, so no definition can see its own future |
| The per-hand series | compiled by the engine's own pieces (`compile_filters`, `_from_clause`, `_expand_sources`, `_apply_cutoff` -- the same imports `analytics_profit` uses), parameterized on every backend |
| Session segmentation, bb/100, peak/low | `session_analytics.build_sessions` / `summarize_sessions` -- the Session Viewer's own arithmetic (30-minute gap, currency change) |
| Stake and format separation | the `big_blind` and `format` dimensions #1061 added, plus a new additive `currency` dimension |
| Rake | the `total_rake` metric #1061 added, and the per-hand `HandsPlayers.rake` column |
| Sharing a window | #1061's `build_export` (`export_window`), with its redaction, small-cell suppression and manifest hash |
| Source drilldown | the engine's `run_hand_ids` (`window_hand_ids`) |

The one new query shape -- a per-hand-player series -- follows `analytics_profit`'s
established pattern: the engine compiles the filters, joins and cutoff, and the
money columns are read **once per distinct (hand, player) pair**, so a hand with
three decisions contributes its result once.

## Windows

```python
from datetime import datetime
from fpdb_3_legacy.research_longitudinal import Window, window_report, compare_windows

filters = {"player": ["Hero"]}          # engine filters; membership is ONLY this
day1 = Window(start=datetime(2026, 3, 1), end=datetime(2026, 3, 2))
report = window_report(db, filters, day1)

last50 = Window(end=datetime(2026, 3, 4), hand_count=50)   # last 50 hands before the bound
pre_post = compare_windows(db, filters, day1, Window(start=datetime(2026, 3, 2), end=datetime(2026, 3, 4)))
```

* `start` is inclusive, `end` is a **strict** upper bound (the engine's `Cutoff`):
  a hand starting exactly at `end`, and every tie with it, is outside. That is
  what makes "no future leakage" enforceable instead of promised.
* `hand_count` keeps the last N distinct hands inside the bounds, chronologically.
  An incomplete window (fewer than N hands exist) says so in its notes.
* A longitudinal window is **per player**: rows spanning several players are
  refused with guidance, because the session segmentation (a 30-minute gap ends
  a session) is meaningless across players. Narrow the filters to one identity.
* Pre/post comparisons require bounded, ordered, disjoint windows; overlapping
  or unbounded windows are refused.

## What a report carries

| Field | Meaning |
| --- | --- |
| `hands`, `sessions`, `distinct_days`, `players` | volume, with the session count from the Session Viewer's segmentation |
| `profit_minor`, `currency` | realized money -- **withheld when the window spans several currencies** (bb figures are unitless and stay) |
| `profit_bb`, `bb_per_100`, `bb_hands` | realized net bb/100, normalized hand by hand against each hand's own big blind; hands without a usable big blind (fixed-limit sentinel) stay out of bb figures and are noted |
| `ev` | all-in adjusted EV **over priced hands only** (`allInEVCalculated`), with `coverage` and a `priced`/`unsupported` status. The stored `allInEV` defaults to realized profit on unpriced hands, so summing it everywhere would fill missing EV from profit -- refused |
| `rake_minor`, `rake_per_100_hands` | rake, separate from profit |
| `rewards_status` | always `not_recorded`: the schema holds no rewards/rakeback column, and nothing is derived from profit |
| `max_drawdown_minor`, `max_drawdown_bb` | worst peak-to-trough drop of the window's cumulative series |
| `stake_exposure` | per big blind: hands, profit in bb, bb/100 -- a stake transition shows up here as a fact, never as advice |
| `games`, `formats`, `currencies`, `mixed_stakes` | composition, with a note when stakes are mixed (bb figures are normalized per hand; read the exposure, not only the pool) |
| `uncertainty` | see below |
| `hand_ids`, `actual_start`, `actual_end` | the source hands (drilldown) and the bounds the window actually covered |
| `notes` | every limit above, stated in the data |

## Uncertainty

`uncertainty` is a **deterministic cluster bootstrap over sessions** -- the
independent unit, named in every interval -- because hands inside a session
share a table, a stake and a sitting and are not independent draws. The
interval is a 95% percentile interval over 2000 replicates with a fixed seed:
the same rows always produce the same numbers, on any machine. When fewer than
two sessions carry a usable big blind, the status is `unsupported` with the
reason, never a narrow interval that would make a rumour look measured.

## Export and drilldown

```python
from fpdb_3_legacy.research_longitudinal import export_window, window_hand_ids
from fpdb_3_legacy.research_export import verify_manifest
import json

export = export_window(db, filters, day1)     # #1061 contract: redaction, suppression, hash
paths = export.write("~/research-exports/day1")
assert verify_manifest(json.loads(open(paths["manifest"]).read()), export.document)

window_hand_ids(db, filters, day1)            # == report.hand_ids: the source hands
```

Calendar windows export through #1061 unchanged. **Hand-count windows are
refused** by both `export_window` and `window_hand_ids`: "the last N hands" is
a position in a chronological series, not an engine-expressible filter, and
naming the hands would put hand ids into a shareable file. Drill down through
the report's `hand_ids` instead.

## Limits, stated in every report's notes

* Descriptive only: observed profit and stake changes are not evidence of
  skill, coaching, or a recommendation to move up.
* A bb/100 difference between fixed windows over unequal volumes or changed
  game/stake composition is partly composition, not performance; the
  comparison says which changed.
* The series covers hands with at least one recorded action for the player
  (the engine's decision base); a dealt hand with no recorded action is not in
  it.
* EV figures cover priced hands only; rewards/rakeback are not recorded.
* Local data, post-session only: nothing here monitors a live session, calls a
  network, or scores anything.

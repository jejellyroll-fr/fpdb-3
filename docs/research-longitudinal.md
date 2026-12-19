# Longitudinal performance windows (#1062)

#1061 made it possible to take a population's aggregates out of the application
safely. #1062 asks what those aggregates mean *over time*: did realized results
change between two fixed windows, at which stakes was the volume played, and
how sure can anyone be of a bb/100 figure. `fpdb_3_legacy/research_longitudinal.py`
is the **descriptive** half of that question. It deliberately does not answer
the causal one -- nothing in it reads observed profit or rising stakes as
skill, coaching, or a recommendation to move up.

These cover the **five tranches**. The first (`research_longitudinal.py`)
is the fixed-window reports; the second (`research_longitudinal_series.py`,
see *Series derivatives* below) reads the same series along its axis: dated
stake-transition events, per-session bankroll quotes, incremental watermarks;
the third (`research_longitudinal_export.py`, see *Versioned longitudinal
export* below) lets a study leave the machine under the #1061 contract; the
fourth (`research_longitudinal_paired.py`, see *Consented paired analysis*
below) compares two windows of one identity under explicit consent; the fifth
(`GuiLongitudinalStudy.py`, see *Study Explorer panel* below) puts all of it
in front of a user as a read-only, local panel.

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

## Series derivatives (second tranche)

`fpdb_3_legacy/research_longitudinal_series.py` reads the *same* per-hand
series along its axis. Every function takes the rows `read_series` returns
(or reads them itself) and adds no population definition of its own.

```python
from fpdb_3_legacy.research_longitudinal import Window, read_series
from fpdb_3_legacy.research_longitudinal_series import (
    SeriesWatermark, read_series_since, session_quotes, stake_transitions,
)

rows = read_series(db, filters, Window())       # the whole history, per player

for event in stake_transitions(rows):            # dated stake changes
    print(event.at, event.direction, event.from_big_blind_minor, "->", event.to_big_blind_minor)

for quote in session_quotes(rows):               # one bankroll candle per session
    print(quote.number, quote.open_bb, quote.high_bb, quote.low_bb, quote.close_bb)

rows, mark = read_series_since(db, filters, SeriesWatermark())   # incremental refresh
# store mark.as_dict() with the study; next refresh reads only the new hands
rows, mark = read_series_since(db, filters, SeriesWatermark.from_dict(stored))
```

* **Stake transitions** fire when the big blind, the currency or the game
  category changes between two consecutive hands -- a move from NLHE to PLO
  at the same big blind is a transition too. `direction` orders the big blinds
  within one currency only (`up`/`down`/`flat`); a currency change, or a side
  without a usable big blind, is `incomparable` rather than a guessed order.
  A window opening mid-stake does not invent a transition at its first hand.
* **Session quotes** are one open/high/low/close candle per session in bb,
  chaining across the window (a close is the next open). The segmentation is
  the Session Viewer's own (`build_sessions`); the candles only reshape its
  figures. A session with no usable big blind carries null bb figures and
  does not advance the curve; high/low are null in a mixed session, because
  the extremes would be partial. bb figures are unitless and stay across a
  currency change, as in the window report.
* **Watermarks** make a stored study refresh incrementally: the lower bound
  goes to the engine as the inclusive `date_from` at the watermark's
  timestamp, and the rows at that exact timestamp are dropped in Python
  against the (start time, hand id) position -- hands sharing a timestamp
  are ordered by hand id, the same order the series SQL uses. An empty
  watermark reads the whole history; a watermark past the last hand returns
  nothing and stays unchanged. Filters must not carry their own date bounds,
  as with windows, and the series stays per player.

Descriptive only, as everywhere here: an observed transition or a rising
quote curve is not evidence of skill, coaching, or a recommendation to move
up. Local data, post-session only: nothing here monitors a live session or
calls a network.

## Versioned longitudinal export (third tranche)

`fpdb_3_legacy/research_longitudinal_export.py` lets one window study leave
the machine as a new kind in the #1061 schema family -- same `schema` id,
same integer `schema_version` gate, same manifest shape and the same
`content_hash`, so #1061's own `verify_manifest` verifies it unchanged.

```python
from fpdb_3_legacy.research_longitudinal import Window
from fpdb_3_legacy.research_longitudinal_export import export_longitudinal_study
from fpdb_3_legacy.research_export import verify_manifest
import json

export = export_longitudinal_study(db, filters, Window(start=..., end=...))
paths = export.write("~/research-exports/day1")   # longitudinal.json + manifest.json (+ quotes.csv)
assert verify_manifest(json.loads(open(paths["manifest"]).read()), export.document)
```

* **Never written**: source hand ids, screen names, account identifiers, and
  the exact timestamps of individual hands (`hand_ids`, `actual_start`,
  `actual_end` are stripped; transition events keep their date, not their
  hand id). Every *observed* timestamp is coarsened to its date -- transition
  dates, session bounds; the only time-precise values are the caller's own
  window bounds and cutoff, which are the question, not the data.
* **Small windows**: a window holding fewer hands than `small_cell_threshold`
  is a small cell itself -- its result figures (profit, bb/100, drawdown,
  priced EV, interval bounds) and its dated events are withheld, while its
  counts and composition stay (the document-level sample #1061 always
  exports). A threshold of 0 disables suppression explicitly.
* **Permissions** reuse #1061's `ExportConfig` as-is: identity filters are
  redacted from the criteria by default; rake follows `include_rake` (off by
  default); the stake-carrying sections (per-stake exposure, dated
  transitions) follow `include_stakes` and are withheld whole without it; the
  uncertainty interval follows `include_intervals`.
* **Small cells** follow `small_cell_threshold`: per-stake rows under the
  threshold are withheld one by one; the session quote series is withheld
  *whole* when any session is under it, because its chained open/close values
  would let a reader subtract a withheld session out of its neighbours.
* **Hand-count windows are exportable here**, unlike #1061's population
  export: that refusal exists because `build_export` must embed an
  engine-expressible query, and this document carries computed aggregates --
  no hand is named either way.
* **Deterministic**: the same rows and the same config always produce the
  same bytes and the same hash, on SQLite and PostgreSQL alike (the live
  parity test compares the documents field for field and the hashes equal).
* A consumer reads the document back through `load_longitudinal_export`,
  which refuses unknown schemas, newer versions and wrong kinds; the tests
  round-trip every export through an independent validator built on the
  shipped `LONGITUDINAL_JSON_SCHEMA`.
* `write()` is safe to re-run into the same directory: a re-write that
  withholds the quote series removes a stale `quotes.csv`, so the directory
  never contradicts the manifest it just replaced.

## Consented paired analysis (fourth tranche)

`fpdb_3_legacy/research_longitudinal_paired.py` compares two fixed windows of
**one identity** as dependent samples -- the pairing #1062 asks for. The
pairing is the sensitive act (it asserts two windows belong to the same
person, and #1061 redacts identity by default), so it is **opt-in**:

```python
from fpdb_3_legacy.research_longitudinal import Window
from fpdb_3_legacy.research_longitudinal_paired import (
    PairedConsent, compare_paired, export_paired,
)
from fpdb_3_legacy.research_export import verify_manifest
import json

consent = PairedConsent(granted=True, statement="the caller consents to this pairing")
comparison = compare_paired(db, filters, before, after, consent=consent)  # refused without consent
print(comparison.delta_bb_per_100, comparison.interval.low, comparison.interval.high)

export = export_paired(db, filters, before, after, consent=consent)
paths = export.write("~/research-exports/paired")   # paired.json + manifest.json
assert verify_manifest(json.loads(open(paths["manifest"]).read()), export.document)
```

* **Consent gate**: `compare_paired` and `export_paired` refuse without
  `PairedConsent(granted=True)`; the grant and the caller's statement are
  recorded in every export (`consent`, `disclosure_review.pairing_consented`),
  and the reading gate refuses a document whose consent is not granted.
* **Shared window checks**: ordered, disjoint, bounded -- extracted into
  `research_longitudinal._check_comparison_windows` so the paired analysis
  enforces exactly what `compare_windows` enforces; the series stays per
  player, so the pairing is by construction one identity.
* **Delta interval**: a deterministic percentile bootstrap (fixed seed, 2000
  replicates, 95%) that resamples the sessions *within each window* -- the
  documented unit -- and differences the two rates. Pairing cancels
  identity-level effects in the difference; cross-window session dependence
  is **not modeled**, and the limits say so. Fewer than two usable sessions
  on either side gives an explicit `unsupported` with the reason.
* **Export under the #1061 contract**: a new kind (`paired_window_comparison`)
  in the same schema family -- same schema id, version gate, manifest shape
  and `content_hash`, so #1061's `verify_manifest` verifies it unchanged.
  Both reports go through the third tranche's `_exported_report` (hand ids
  and exact hand timestamps stripped, `ExportConfig` permissions applied,
  small windows withheld) under per-side prefixes; the delta and its interval
  are withheld when either window is a small cell, because a delta over
  withheld results would re-derive them. No raw identifiers, observed
  timestamps coarsened to dates, deterministic bytes, independent validator
  round-trip -- the same self-checks as the third tranche.

## Study Explorer panel (fifth tranche, UI)

`fpdb_3_legacy/GuiLongitudinalStudy.py` puts the studies above in front of a
user inside the application, as a read-only, local panel reached from the
Study Explorer's footer ("Longitudinal Study" button, wired through
`fpdb.pyw`'s tab opener). It is a **view over the same modules**, not a new
engine: every figure it shows is computed by `read_series`, `compare_windows`,
`read_quotes`, `read_transitions`, `export_longitudinal` and
`compare_paired`, with the panel only choosing windows and rendering results.

* **Windows**: two `WindowEditor` widgets (calendar bounds or a fixed hand
  count, the same `Window` contract the modules take); an inverted pair is
  repaired on toggle rather than silently queried.
* **Report zone**: the hand-checked figures (hands, sessions, days, profit,
  bb/100, all-in EV with its coverage, the uncertainty interval with its
  documented unit and replicate count, drawdown, rake, rewards) plus the
  stake-exposure table, the report's own notes, the dated stake transitions
  and the per-session quote series.
* **Quotes chart**: a native `QPainter` widget (`QuotesChartWidget`) drawing
  one candlestick per session quote -- read-only, no network, no tracking.
  Its geometry is a pure method (`candle_geometry()`), so the offscreen tests
  assert exact candle positions and the painted frame without a display.
* **Export**: writes the versioned longitudinal export to a directory the
  user picks, under the #1061 contract exactly as the module does -- the
  panel adds no field and removes none; the status line shows the manifest
  hash.
* **Paired comparison**: the consent checkbox only **plants the grant**
  (`PairedConsent` built from the checkbox and the statement field); the gate
  itself stays in `research_longitudinal_paired.py`. A refusal -- missing
  consent, mismatched identity across the windows, small cells -- is surfaced
  in the status line, never hidden.
* **Errors** appear in status labels rather than modal dialogs, so the
  offscreen tests can drive the real widgets and assert what the user sees.
* Labels are plain strings, like the rest of the Study Explorer: no new
  translatable `N_()` msgids were added in this tranche.

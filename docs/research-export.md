# Research export: privacy-preserving population observations (#1061)

The Research/Study Explorer answers population questions over the analytics
rows (#297): how often a spot folds, what sample stands behind the rate, which
games and stakes it spans. `fpdb_3_legacy/research_export.py` writes those
answers **out** -- as versioned data a researcher can re-analyse offline --
without writing out the people behind them. The contract half (schema id and
version, observation kinds, canonical hash, JSON Schema, readers) lives in the
sibling module `fpdb_3_legacy/research_export_manifest.py`, so the writer
cannot quietly change what a consumer validates against.

This is an **opt-in, aggregate, local-only export**. It is not a hand-history
format, not an upload, and not a tracking channel: nothing in the module opens
a socket, and the files go only to a directory the caller chooses.

## First tranche (this PR)

What ships here:

* a versioned JSON document (`observations.json`), a flat CSV rendering
  (`observations.csv`) and a deterministic manifest (`manifest.json`) holding
  the SHA-256 of the canonical document;
* the population criteria (canonical engine filters, cutoff, grouping), the
  exact opportunity/action denominators, the distinct sample units (decisions,
  hands, players, sessions), the observed window, missingness (actor and
  bettor hand-state coverage), cluster-adjusted intervals, and the caveats the
  Study Explorer already states;
* variant/format/stake scope (games, limits, cash-or-tournament, big-blind
  levels) so two variants are never averaged into one number;
* small-cell suppression **on by default** (cells below 5 opportunities are
  withheld and counted), identity redaction **on by default**, room names and
  rake **off by default**, and a disclosure-review block that says a human
  should look before the file leaves the machine;
* observed action frequencies labeled `observed_frequency`, realized money
  labeled `observed_value`, equity-model EV labeled `model_derived` -- never
  mixed into one number.

What deliberately does **not** ship here (follow-ups):

* the paired/dependent-sample export with authorized linkage (#1062);
* per-combo probabilities and any range reconstruction from aggregates --
  explicitly unsupported, see *Limits of inference* below;
* a GUI export dialog; the entry point is the Python API.

## Usage

```python
from fpdb_3_legacy.analytics_cohorts import all_opponents
from fpdb_3_legacy.analytics_query import Query
from fpdb_3_legacy.research_export import ExportConfig, build_export

# The query is the canonical engine query -- the same object the Study
# Explorer runs -- so the export's denominators are the dashboard's.
cohort = all_opponents()
applied = cohort.apply({"game": "holdem", "street": "flop"})
query = applied.query(metric="fold_frequency", group_by=("position",))

export = build_export(db, query, config=ExportConfig())  # safe defaults
paths = export.write("~/research-exports/flop-fold-by-position")
# -> observations.json, manifest.json, observations.csv
```

A consumer verifies an export it was handed without trusting the tool that
made it:

```python
from fpdb_3_legacy.research_export import load_export, verify_manifest
import json

document = load_export("observations.json")          # refuses newer schemas
manifest = json.loads(open("manifest.json").read())
assert verify_manifest(manifest, document)            # recompute the SHA-256
```

## Privacy contract

| What | Default | How to change |
| --- | --- | --- |
| Screen names, account ids, hand ids, session ids | **never exported**; identity filters (`player`, `identity`, `hand_id`, ...) are redacted to `"[redacted]"` in the criteria and listed in `redactions` | no option: this is the contract, not a setting |
| Breakdowns keyed by identity (`group_by=("player", ...)`) | **refused** (`ValueError`) | no option |
| Small cells (< 5 opportunities) | **withheld** (counts, rate, interval all `null`, `suppressed: true`) and counted in `suppression` / `disclosure_review` | `ExportConfig(small_cell_threshold=...)`; `0` disables, accepting the risk explicitly |
| Room (site) names | **out** (redacted; `site` grouping refused) | `ExportConfig(include_room=True)` |
| Stake levels (big blind, cents) | **in** (aggregate game metadata) | `ExportConfig(include_stakes=False)` |
| Rake (attributed to the population's hand-player pairs) | **out** | `ExportConfig(include_rake=True)` |
| Intervals | **in** | `ExportConfig(include_intervals=False)` |

A suppressed cell is **not a zero**: zero opportunities are reported as zero
(an absent outcome is a fact about the population), while a withheld cell
carries `suppressed: true` and no counts. The manifest counts both, so a
reader can tell them apart.

`disclosure_review.reviewed` is always `false` when written: suppression and
redaction are defaults, not a guarantee against every re-identification, and a
human should review the manifest before sharing the file.

## Data dictionary (schema `fpdb-3.research-export`, version 1)

The machine-readable contract is `EXPORT_JSON_SCHEMA` in
`research_export_manifest.py`; the tests
round-trip every export through an **independent** validator built on it
(`tests/helpers/research_export_validator.py`), so writer and checker cannot
drift together. Top-level fields of `observations.json`:

| Field | Meaning |
| --- | --- |
| `schema`, `schema_version`, `kind` | `fpdb-3.research-export`, `1`, `aggregate_population_observations` |
| `study_id` | the Study Explorer study id, or `null` |
| `generator` | `{name, version}` of the tool that wrote the file |
| `population.criteria` | the engine filters that define the population, **redacted**; the reproducible query config |
| `population.numerator` | the numerator filters, redacted the same way |
| `population.cutoff` | `{start_time, provenance}` strict upper bound, or `null` |
| `population.group_by` | the breakdown dimensions |
| `population.semantics` | which event-model families the question touches: `actor`, `line` (ordered action lines), `board`, `pot`, `stack`, `sizing` |
| `population.scope` | `games`, `limits`, `formats`, `stakes_bb_cents`, `rooms` (only when permitted) -- what the population actually spans |
| `population.window` | `{start, end}`: the hand times the population actually covers |
| `sample` | `decisions`, `hands`, `players`, `sessions` -- the distinct sample units |
| `missingness` | `decisions`, `actor_states_known`, `facing_states_known`: how much of the population has classified cards |
| `observations` | one entry per outcome tally (and per extra metric): `metric`, `kind`, `unit`, `response`, `opportunities`, `actions`, `value`, `rate`, `frequency_bp`, `interval`, `suppressed` |
| `breakdown` | `dimensions`, `metric`, `kind`, `unit`, `rows` (each with `group`, counts, `suppressed`), `suppressed_cells`; `null` when ungrouped |
| `suppression` | `small_cell_threshold`, `suppressed_observations`, `suppressed_cells` |
| `redactions` | every field whose value was withheld, with the reason |
| `notes` | the Study Explorer's own caveats for this population |
| `limits` | the inference limits (below), stated inside the data file |
| `disclosure_review` | what was suppressed/redacted/disclosed, and `reviewed: false` |

`manifest.json` carries `content_hash` (`sha256:<hex>` over the canonical
document: sorted keys, compact separators, ASCII escapes), the query
description **built from the redacted criteria**, the config echo, the counts,
and the same disclosure-review block. The document carries no wall-clock
timestamp: the same database, query and config produce byte-identical files.

Observation `kind` values:

| Kind | What it claims |
| --- | --- |
| `observed_count` | a sample unit (decisions, hands, players, sessions) |
| `observed_frequency` | a rate counted from observed actions (fold/call/raise/bet/check) |
| `observed_value` | a realized money or sizing aggregate (profit, rake, averages) |
| `model_derived` | a number from the equity model (all-in EV) -- never read it as a frequency |

## Authorized use

* Offline research on your **own** database, or on data you are authorized to
  analyse. Respect the room's terms of service and any applicable data
  protection law; the export does not grant rights the underlying data does
  not give you.
* Share only aggregates you have reviewed (`disclosure_review`), and only
  where the recipients are authorized to see them.
* Do not use the export to identify, profile or target individual players.
  The redaction defaults exist because aggregate poker data can still
  re-identify people when cells are small or populations are narrow.

## Aggregate vs row-level

The export is **aggregate only**. It contains no hand ids, no screen names,
no account identifiers, no card-level rows and no hand histories. The
row-level data stays in the local database behind the existing drill-down;
the export deliberately cannot open it. A breakdown keyed by a person is
refused rather than redacted, because no aggregate is left once the key
itself is a person.

## Limits of inference

Stated in every export's `limits` array, and worth repeating:

* Observed frequencies are counts over **this** population, conditioned on
  the betting that created it -- never what a different policy would have
  produced.
* Decisions whose cards were never shown remain **unknown**, not a category;
  `missingness` says how much of the population that is (showdown censoring).
* `model_derived` values (all-in EV) come from the equity model and are
  labeled as such; they are not observations.
* **No per-combo probabilities are derived, and no unique range
  reconstruction from these aggregates is supported.** Many ranges are
  consistent with any aggregate; the export does not pick one.
* Intervals are cluster-adjusted Wilson intervals under a declared
  intra-cluster correlation (`ExportConfig.icc`, default 0.05); they are
  only as good as that assumption and the cluster counts behind them.
* Small samples are hints: read the counts, not the percentages.

## Versioning

`EXPORT_SCHEMA_VERSION` is `1`. `load_export` / `validate_export_document`
refuse a document whose `schema_version` is newer than the running module
(upgrade fpdb-3 rather than reading it half-way), a foreign `schema` id, or a
missing section. Schema changes that alter meaning bump the version; the
tests pin the current version and the refusal of newer ones.

# Preflop opportunities export (#1280)

## Cross-reader fixture

`tests/fixtures/preflop_reader_1280/` contains a synthetic export and its
manifest. `local-row-map.json` is a separate local test record and is never
part of the export. It pins the digest and the three `(hand_id, action_index,
spot)` rows. The five candidate hands include four in-scope hands, four Hero
decisions and three exported decisions. One in-scope decision misses the
requested spots and one hand is outside the game scope. A second Hero turn
keeps its own index and is excluded when it no longer meets a spot predicate.
The two tags on one hand do not duplicate that hand.

The actual PreflopAdvisor reader is tested at revision
`e18feb48c06d5a76772d7b75106d38d737d17f0e`, which includes support for the flat
v1 review entry used here. The contract test checks the generated export,
empty selection and a tampered manifest pair. To repeat it with a local
checkout of that revision, run

```sh
FPDB_PREFLOP_READER_ROOT=/path/to/PreflopAdvisor python -m pytest -q -o addopts= \
  tests/test_preflop_reader_contract_1280.py
```

The `Preflop reader contract` workflow also runs the producer against fresh
PostgreSQL 16 and MySQL 8.4 services. The opt-in server tests require empty
databases named `fpdb_wave10_1280_*` and refuse nonempty databases. The
observed rows and local map do not establish strategy matches or EV coverage.

#1279 pinned the v1 hand-review contract so that offline consumers could rely on
byte-stable review payloads. #1280 asks for the next step: take the **exact
observed preflop decisions** of a defined population out of the application for
offline study, with **coverage counts** that state what the selection saw next
to what it exported. `fpdb_3_legacy/research_preflop_opportunities.py` is that
export. It is an opt-in, local-only, anonymized-by-default export in the #1061
family -- not a solver output, not an automatic annotation write, and not a
second analytics engine.

## Why this is not a second analytics engine

| Need | Reused contract |
| --- | --- |
| The population | the engine's own drill-down (`run_hand_ids` with the Study Explorer's compiled filters) -- the selection's population is the dashboard's population by construction |
| Each decision's payload | the **pinned v1 builder** `build_hand_review` (#1279/#1309), at a fixed `selected_decision` -- byte-stable and testable against the pinned fixtures in `tests/fixtures/hand_review_contract/` |
| The spot words | `hand_review_spots`' own `_pot_type`/`_aggressor` -- the predicates read the situation model through the same functions the whole-hand document uses |
| The export envelope | the #1061 family: versioned schema, canonical manifest with a content hash, opt-in disclosures with the safe configuration as the default, deterministic bytes (explicit UTF-8 `write_bytes`, no newline translation), local only, no network |

The multi-decision-per-hand representation lives in this module's **own**
versioned document (`fpdb-3.preflop-opportunities` v1). The pinned v1 review
contract itself is **not changed**: each qualifying decision carries the v1
payload it would have had at that `selected_decision`. An additive v1.1
extension of the pinned contract would be a separate, versioned, red-first
proposal.

## Selecting opportunities

In Research, choose **Export preflop opportunities…** to review the current
filter selection after the session. The dialog restricts the export to PLO4
pot-limit six-max cash and the stored hero. Incompatible filters and historical
cutoffs are refused. The preview shows eligible and exported counts, exclusions,
disclosures and limitations. Cancel stops the read after the current database
call and discards the result. No files are written until **Save reviewed export…**
is chosen. Select a parent and a new folder name. Existing folders are never
overwritten. The default local export includes hero cards and local hand IDs.
This dialog exports all eligible decisions in the filter scope. It does not
offer a separate favorites or manual-selection mode.

```python
from fpdb_3_legacy.research_preflop_opportunities import (
    OpportunityScope,
    build_opportunities_export,
    select_opportunities,
)

filters = {"player": ["Hero"], "site": ["PokerStars"]}   # engine filters
selection = select_opportunities(db, filters)
# selection.decisions  -> (hand_id, action_index, spot) per qualifying decision
# selection.coverage   -> candidate/eligible/exported counts + exclusions by reason

export = build_opportunities_export(db, filters)   # nothing written yet
export.preview()                                   # the consent surface
export.write("/tmp/my-study")                      # the explicit opt-in step
```

* **Spots** (tranche 1, PLO4 cash 6-max): `bu_unopened` (folded to the button),
  `bu_facing_limpers` (button facing one or more limpers), `bb_vs_bu_open`
  (big blind facing a single button open). The `SPOT_PREDICATES` registry is
  extensible; unknown spot names are refused, never silently ignored.
* **Scope**: `OpportunityScope(game="PLO", table_size=6, game_type="ring")` by
  default. Out-of-scope hands are counted under `out_of_scope_game` /
  `out_of_scope_format` / `out_of_scope_table_size`, never silently dropped.
* **Coverage counts**: `candidate_hands`, `eligible_hands`,
  `eligible_decisions`, `exported_decisions`, `exclusions` (by reason, sorted)
  and `unavailable` (hands that could not be read back). A consumer can always
  recompute the denominator from the document.
* **Selection method** is pinned to `all_eligible` in this tranche; a
  favorites/manual distinction branches when the annotation-selection work
  lands.

## The document and its verification

`write()` produces `opportunities.json` (the document) and `manifest.json`
(the canonical manifest with `content_hash`). The document carries:

* `selection`: method, spots, scope, the **redacted** filters, the hero
  (`<redacted>` unless `include_hero_name`);
* `coverage`: the counts above;
* `decisions`: one entry per qualifying decision -- `hand_id`, `action_index`,
  `spot`, and the decision's **v1 review payload, redacted**;
* `redactions`: every field withheld, with its reason;
* `limitations` and `disclosure`: what this export is not, and what the config
  permitted.

Verification, independent of the producer:

```python
from fpdb_3_legacy.research_preflop_opportunities import (
    load_opportunities,
    validate_opportunities_document,
    verify_opportunities_manifest,
)

document = load_opportunities("opportunities.json")
validate_opportunities_document(document)          # structural + version gates
verify_opportunities_manifest(manifest, document)  # content hash over canonical bytes
```

`OPPORTUNITIES_JSON_SCHEMA` is also exported for validators that read a JSON
schema; the version ceiling lives in the validator, not the schema keyword set.

## Privacy configuration

`OpportunityExportConfig` defaults are the safe configuration (#1061 family):

| Option | Default | Effect when enabled |
| --- | --- | --- |
| `include_hero_name` | `False` | player names stay out; the hero reads `<redacted>` |
| `include_room` | `False` | room, table and event identifiers stay out |
| `include_site_hand_no` | `False` | site hand numbers stay out |
| `include_exact_times` | `False` | timestamps are coarsened to the date |
| `include_hero_cards` | `True` | the hero's own hole cards ride along -- approved for this local opt-in export of the user's own hands; the disclosure is stated in the document and the manifest |

Identifying **filter** values are redacted in the echoed filters as well, so
the manifest cannot leak what the payload withholds. Every supported filter was
audited against `analytics_query.FILTERS`:

* `player` / `players` / `hero` answer to `include_hero_name`; `site` /
  `table` / `tournament_id` (the room's own event identifier) answer to
  `include_room`;
* `identity` -- linked `(site, alias)` pairs -- is redacted **per component**
  in every representation the engine accepts (a `{site: alias}` mapping,
  `"Site:alias"` strings, listed or bare, and `(site, alias)` pairs): the site
  component answers to `include_room`, the alias to `include_hero_name`, and
  with both denied the whole value is withheld. An unparseable value fails
  closed and never echoes;
* start-time bounds (`date_from`, `date_to`, `hand_before`) are coarsened to
  the date unless `include_exact_times`, exactly like the payload's
  `played_at`;
* internal ids (`hand_id`, `session`) stay echoable -- the document's
  limitations declare them preserved for local traceability back to the
  database.

Every withheld field is listed in `redactions` with its reason. There is no
network access and no upload path anywhere in the module.

## Limits of inference

* These are **observed decisions of one hero in one filtered population** --
  frequencies of what happened, not probabilities of what should happen. No
  solver nodes, no EVs, no range assumptions.
* Coverage counts describe the selection, not the population's true
  opportunity rate: hands the importer never saw are invisible to it
  (`unavailable` counts read-back failures only).
* A hand can contribute several decisions (multi-decision-per-hand); the
  document's own schema represents that, the pinned v1 payload does not.
* Offline research use only; nothing here writes back into the application.

## Synthetic example

The test suite builds the whole pipeline against synthetic data only -- no real
user data is committed anywhere:

* pinned-contract predicates: `tests/fixtures/hand_review_contract/bu_spots.json`
  distinguishes the 1.5 BB unopened pot from the 2.5 BB limped pot from day one;
* end-to-end SQLite: `tests/fixtures/hands/pokerstars/review/plo_bu_unopened_6max.txt`
  (and its two siblings) are synthetic PokerStars PLO 6-max histories that
  import, review and classify through the real importer and the default loader;
* a consumer test validates a written export with an **independent** validator
  (`tests/helpers/research_export_validator.py`) and tampers with it to prove
  the hash check fails.

Backend parity: the selection runs on the engine's compiled queries, and
`tests/test_research_preflop_opportunities_postgres.py` exercises the same
export against a live PostgreSQL (and MySQL, when a server is available) --
same decisions, same coverage, same bytes.

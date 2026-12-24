# Wave 6 — Triple Draw Advantage certification

## Release decision

**PARTIAL / NO-GO to close #1500.** The Research service, versioned ledger, seven rate rows, matrix, decision summaries and replay entry points are implemented. Independent synthetic and native fixture checks pass. Production response-rate certification is blocked because the only resolved PokerStars.COM 2–7 profile leaves the full-bet cap and all-in reopening threshold unknown. The service correctly keeps Raise Pat vs Draw and Check-Raise Draw Disadvantage `UNKNOWN` under that profile. A fixture-only capped profile proves the response calculation, but does not establish a real room rule. A-5 remains a separate variant bucket and is not covered by the production profile resolver.

## Revisions and recovery

- Wave 6 began from local `development` `659995021f34d0037a48867277f2709d4ebb2397`.
- Current origin was fetched as `3c2eae170c7bac2820966baf8461cacfbfd53c80` (Qt platform selection, #1539); the isolated integration branch was rebased onto it without conflict.
- Wave 5 Research work was recovered as narrow commits. Local object `043e041c80cfd786cad682f34614b315dec72415` was confirmed reachable but not a development ancestor. Its old cumulative parent was not applied. The service, API clarification, Browser worker/UI and native context regression were recovered individually. Protective local branches preserve old candidates; the existing stash was inspected but not applied or removed. Details: [Wave 5 recovery report](#wave-5-recovery).
- The integration contains the prior Wave 6 commits plus follow-up `914836498` (duplicate matrix evidence and positive service evidence) and `6dbf9ffa` (matrix/replay UI). The full final SHA is recorded in the PR and issue update when published.

## Seven statistical contracts

All rates aggregate numerator and denominator counts before division. A decision is keyed by the available stable hand/player/street/action context; draw round and rule version are retained in each partition. Missing evidence is `UNKNOWN`, an unsupported context is `UNSUPPORTED`, and neither is converted to a measured zero. Rate rows retain `known`, `unknown` and `unsupported` counts. Minimum sample is applied after aggregation.

| ID / label | Numerator | Denominator / unit | Support and exclusions |
| --- | --- | --- | --- |
| `bet_draw_advantage` / Bet Draw Advantage | Bets when hero drew fewer cards than the sole active responder | Legal opening bet/check decisions in that exact variant, draw round and relative-draw cell; one decision | Exact exchange counts and same-round opponent evidence required; excludes facing wagers and unknown draws/rights. |
| `bet_draw_disadvantage` / Bet Draw Disadvantage | Bets when hero drew more cards | Same opening decision grain | Same exclusions; strict count comparison, not the display bucket. |
| `bet_equal_draw` / Bet Equal Draw | Bets when exact counts match | Same opening decision grain | Same exclusions. Unsupported where no known opportunity exists. |
| `bet_pat_vs_draw` / Bet Pat vs Draw | Bets by explicit PAT against an opponent with a positive observed draw | Same opening decision grain | PAT must be explicit; a missing/zero discard field is not PAT. |
| `fold_vs_pat` / Fold vs Pat | Folds facing an opening bet by the same-round known PAT opponent | Legal fold/call/raise response decisions facing that opening bet; one response decision | A raise is not an opening bet. Missing bettor identity, draw round, facing action or rights remain unknown/unsupported. |
| `raise_pat_vs_draw` / Raise Pat vs Draw | Legal raises by a known PAT player facing a drawing opponent's bet | Decisions with proven raise rights in that response context | Cap and reopening are required. No inferred cap or universal heads-up exception. |
| `check_raise_draw_disadvantage` / Check-Raise Draw Disadvantage | Legal raise after hero checked and drew more than the same-round bettor | Decisions with a returned action and proven raise rights | Intervening action is retained; no draw action is treated as a betting decision. |

The public profile resolves PokerStars.COM `27_3draw`, Fixed Limit ring hands with a positive big blind and version `pokerstars-com-27-3draw-fixed-limit-ring-v1`. The official PokerStars material supports five-card hands, three draws, four betting rounds and fixed-limit sizing progression; it does not specify the cap or all-in reopening threshold used by this profile. See [PokerStars 2–7 rules](https://www.pokerstars.com/poker/games/draw/2-7/) and [PokerStars Learn: 2–7 Triple Draw](https://www.pokerstars.com/poker/learn/strategies/intro-2-7-triple-draw/). Those missing facts remain unknown. Generic A-5 draw ranking material is not a room-specific betting profile, so A-5 stays separate and unresolved.

## Evidence and outcomes

The hand-authored oracle is [draw_advantage_wave6_oracle.csv](../tests/fixtures/draw_advantage_wave6_oracle.csv): 56 unique decision cases across synthetic opening, response, matrix and variant-bound rows, plus named native-fixture projections and a zero-discard provenance control. Tests compare classifier outputs with expected rows stored independently from production functions. Cases include PAT/PAT, PAT/D1, D1/D2, D2/D1, D2/D2, D3/D4, checked-to, facing bets/raises, cap eligibility, incomplete multiway, opponent identity and round mismatches, and missing evidence.

The persisted Research service test uses an explicit **test-only** capped profile and expects:

| Service rate | Expected | Observed | Verdict |
| --- | ---: | ---: | --- |
| Raise Pat vs Draw | 1/1 | 1/1 | Pass |
| Check-Raise Draw Disadvantage | 1/2 | 1/2 | Pass |
| Fold vs Pat | 1/2 | 1/2 | Pass |

The test ledger asserts hand/decision, hero, sole opponent and exact exchange evidence. Duplicate opponent rows become `UNKNOWN`; they no longer collapse to the last value. Matrix pairs retain one row per opponent, while multiway totals count once per hero decision and partition by variant, rule version, draw round and position. Exact comparisons preserve D3 vs D4 as an advantage even when both display as D3+.

On the anonymized native PokerStars fixture, the default Research route renders all three rounds. The visible first-round opening rows include advantage 0/2, disadvantage 1/3 and equal 1/2; second-round PAT-vs-draw and fold-vs-PAT have positive denominator examples. Production response metrics remain em-dash/UNKNOWN where cap rights are unproven.

### Visual evidence

Captured from the native Qt Research Browser on macOS, 1280×720 logical viewport, anonymized native fixture; all source player names and hand IDs were replaced in the temporary fixture. Screens cover rates, the decision ledger, pairwise cells, multiway summary, and no candidates. The pairwise view keeps the outcome column visible at this size; rule and decision IDs have tooltips for full values. Cross-platform (Windows/Linux), 1× scale and translated-layout captures are not verified.

![Draw Advantage rates](images/wave6/draw-rates.png)

![Pairwise opponent cells](images/wave6/draw-matrix.png)

![Draw Advantage decision ledger](images/wave6/draw-ledger.png)

![Multiway decision summary](images/wave6/draw-multiway.png)

![No matching hands state](images/wave6/draw-empty.png)

The UI adds a matrix tab with pairwise and per-decision summary tables. Double-clicking either a rate-ledger row or pairwise row opens the source hand in the existing replayer. A normal Research result hides the Draw matrix tab and resets to Rates, preventing stale Draw data.

## Validation

Commands run on the integrated candidate:

```sh
uv run --extra test pytest -q tests/test_wave6_draw_advantage_oracle.py tests/test_draw_advantage.py tests/test_draw_advantage_matrix.py tests/test_draw_response_advantage.py tests/test_research_draw_advantage.py tests/test_analytics_query.py tests/test_draw_decision_analytics.py tests/test_fixed_limit_eligibility.py tests/test_fixed_limit_profiles.py tests/test_player_situations.py
uv run --extra test pytest -q tests/test_derived_stats_vpip.py tests/test_stats_new_preflop.py tests/test_stats_fold_checkraise.py tests/test_steal_opportunities.py tests/test_steal_eligible_responder.py tests/test_calc_check_call_raise.py tests/test_calc_3bet_postflop.py tests/test_calc_4bet_postflop.py tests/test_fixed_limit_eligibility.py
uv run --extra test pytest -q -m qt tests/qt/test_gui_research_browser.py
uv run --extra test ruff check fpdb_3_legacy/GuiResearchBrowser.py tests/qt/test_gui_research_browser.py
uv run mypy
git diff --check
```

- Wave 6 classifier/service/persistence/oracle slice: **326 passed**.
- Shared Hold’em/statistics and eligibility non-regression slice: **175 passed**. It includes VPIP/PFR, 3Bet/4Bet, fold/check-raise, steals and eligibility controls. Slices overlap and are not additive.
- Research Browser Qt suite: **54 passed** on isolated rerun. One async worker completion timeout occurred when the Qt suite ran concurrently with two CPU-heavy test processes; isolated full rerun passed. The previously timing-out test also passed alone.
- Repository-wide mypy application check: **no issues found**; gettext merge check and all locale catalog compilation passed.
- Visual screenshot test: **1 passed** with four captures; Ruff and diff check passed.
- Eight targeted manual mutation probes were killed: strict comparison boundary, PAT-zero evidence, bet-vs-raise confusion, cap eligibility, round mismatch, UNKNOWN-to-zero, opponent fanout and future-information leakage. The durable oracle suite carries corresponding permanent cases; manual mutation commands themselves are not checked in.
- Research persistence checks cover first import, incremental import of another variant, repeated report reconstruction, duplicate reimport and cache rebuild equivalence.
- SQLite was the only end-to-end database backend. SQL compiler tests cover SQLite, MySQL and PostgreSQL dialects; no live MySQL/PostgreSQL server was run. No schema migration was added.

## Performance and limits

The one-hand, three-context SQLite microbenchmark measured 200 calls after 10 warmups: before integration **0.668 ms median / 0.867 ms p95**; the latest service candidate measured **0.752 ms / 1.010 ms**. The sample is too small to estimate production-scale throughput. Research still materializes candidate IDs and hand objects, so memory scales with selected history size. Full figures and reproduction script: [Research database and performance check](mixed-games-1500-db-performance.md).

## Variant coverage and release blockers

| Area | Evidence | Status |
| --- | --- | --- |
| PokerStars.COM 2–7 Fixed Limit ring | Production profile, legal opening decisions and 3-round native fixture | Partial: response raises UNKNOWN until authoritative cap/reopening rules are available |
| A-5 Triple Draw | Separate classifier bucket; exact 0–5 exchange bound | Not production-profiled; no room-specific legal rights or certified rate |
| Heads-up | 56-row independent oracle and persisted positive response fixture | Pass on supported facts; unknown legality remains excluded |
| Multiway | Exact pair cells plus one-per-decision mutually exclusive categories | Pass on oracle/fixture; duplicate evidence is UNKNOWN |
| Hand drill-down | Rate ledger and matrix double-click to source replayer | Implemented and Qt tested |
| PostgreSQL/MySQL | Dialect compiler tests only | Not end-to-end verified |
| PT4 #616 | No PT4 path in candidate diff; no PT4 database, branch, export or workflow accessed | Protected and untouched |

Because the real-room cap and reopening threshold are not evidenced, this branch must not report production Raise Pat vs Draw or Check-Raise Draw Disadvantage as certified. #1500 remains open. No PT4 files, tools, data, branches or issue metadata were changed.

## Wave 5 recovery

The request's `043e041` commit is real and not an ancestor of the pinned `development`. The old cumulative `1d0bb7` and `cbdbafb` refs were preserved locally but not applied wholesale. Agent 1 created protective branches before integration and recovered these narrow changes on an isolated base: service/tests (`d74c96b3c`), API scope clarification (`21712558d`), worker and Browser dispatch/render (`74c3dc67b`), and native context regression (`b6a598748`). Recovery verification: 5 focused service/context tests and 51 Qt tests passed on its recovery branch; Ruff and `git diff --check` passed. Full provenance is in the campaign's local recovery report and branch history.

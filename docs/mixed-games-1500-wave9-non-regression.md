# Wave 9 — Independent non-regression review

## Scope and verdict

**GO WITH DOCUMENTED LIMITATIONS** for the locally reviewed cumulative revision `08327700c`, against development `468d6683b`. This is a local QA verdict. It does not certify external PR checks, approvals, or merges. The mutation report records a separate exact-SHA replay of all 45 targeted mutants.

The comparison used isolated SQLite databases built from repository fixtures. No PT4 database, credentials, private histories, processes or existing worktrees were accessed. The diff from `468d6683b` to `08327700c` contains no changes to the protected PT4 paths, corpus action oracle or workflows. `git diff --check` passed.

## Functional comparisons

| Corpus | Development | Candidate | Result |
| --- | --- | --- | --- |
| Golden NLHE | 31 hands, 6 players, 186 hand/player rows | Same | Identical JSON for 34 per-hand fields and 21 statistical outputs per player |
| Family fixtures | 7 hands, 10 players, 21 hand/player rows | Same | Identical JSON for the same fields and outputs |

The golden corpus covers VPIP, PFR, 3-bet, 4-bet, fold to 3-bet, fold to 4-bet, RFI, open limp, steal, squeeze, C-bet, fold to C-bet, check-call, check-raise, WTSD, W$SD and aggression frequency. The snapshot compares persisted player flags per hand and player, as well as HUD stat outputs using the application's SQL aggregation aliases. Check-call is compared as persisted street flags and exercised in the targeted action tests. W$SD uses `wmsd`. The family corpus imports Omaha high and hi/lo, Stud, Razz, five-card draw, Badugi and triple draw. Some conditional metrics have no positive events in these small fixtures. Targeted unit tests supplement those cases. This is not exhaustive coverage of every room or variant.

The comparison script is `tests/manual/wave9_common_stats_snapshot.py`. From each worktree, run

```sh
PYTHONPATH=. "$CAMPAIGN/venv/bin/python" tests/manual/wave9_common_stats_snapshot.py "$CAMPAIGN/common-REV.json"
PYTHONPATH=. "$CAMPAIGN/venv/bin/python" tests/manual/wave9_common_stats_snapshot.py "$CAMPAIGN/families-REV.json" families
```

Replace `REV` with the revision label and compare the resulting files with `cmp`. Both development/candidate comparisons returned exit code 0. The earlier Wave 8 reference `b783b9287` also matched. These are fixture-derived observations and do not claim independent correctness for every unchanged legacy statistic.

## Targeted tests

Run the following command from development and candidate with `PYTHONPATH=.` and `QT_QPA_PLATFORM=offscreen`.

```sh
"$CAMPAIGN/venv/bin/python" -m pytest -q --disable-warnings \
  tests/test_derived_stats_vpip.py tests/test_stats_new_preflop.py \
  tests/test_stats_fold_checkraise.py tests/test_stats_known_hands.py \
  tests/test_stats_regression.py tests/test_stats_squeeze_limpers.py \
  tests/test_steal_opportunities.py tests/test_steal_eligible_responder.py \
  tests/test_calc_cbets.py tests/test_calc_check_call_raise.py \
  tests/test_calc_3bet_postflop.py tests/test_calc_4bet_postflop.py \
  tests/test_fixed_limit_eligibility.py
```

The earlier development comparison passed 225 tests. The current development and candidate golden and family snapshots matched at `468d6683b`. The cumulative focused suite passed 312 tests, including the database parity test. A separate candidate run passed 245 tests from `test_hand_state_omaha.py`, `test_hand_state_native.py`, `test_stud_34bet.py`, `test_player_situations.py`, `test_fixed_limit_profiles.py` and `test_wave9_fixed_limit_rights.py`. These suites overlap and are reported separately.

## Independent source review

- **A — GO locally.** Conflicting opponent rounds and counts are rejected independent of order. Explicit PAT is distinguished from a zero discard when source events are present. Fold vs Pat retains observed raises with unknown rights and rejects a proven impossible response.
- **B — GO locally.** The same resolver feeds decision classification and matrix evidence. Pairwise rows remain distinct from hero decision denominators. Source hand IDs remain separate from site hand numbers. The visual QA includes actual Qt sorting, filtering and Replayer opening.
- **C — GO WITH DOCUMENTED LIMITATIONS locally.** The fixed-limit change requires two non-folded players for an established heads-up state. A third all-in player with one responder does not establish an exception. Unknown room rules remain unknown. A-5 and PokerStars rule limitations are recorded in the rule evidence reports.
- **D — GO locally.** The batch loader is request-scoped and bounded to 128 hand IDs. SQL uses bound parameters, keeps the original action and seat ordering, and falls back to original reads on a batch error. PostgreSQL uses a savepoint for optional reads. Strict action prefixes are indexed by street and cut before the target action. No global cache was added. Reports and ledgers still grow with the number of decisions.
- **E — GO WITH DOCUMENTED LIMITATIONS pending final mutation review.** Independent fixture comparisons and targeted batch tests passed. Engine and mutation verdicts must be taken from the database parity and mutation reports at the final SHA. No PT4 comparison was run.

The original Hand reconstruction, Stats and DerivedStats are unchanged by this campaign relative to the development baseline. The fixed-limit eligibility change is deliberately conservative where a rule is unproven. Native visual checks cover macOS Qt offscreen only. No exhaustive live database or cross-platform GUI claim is made.

Snapshot export checks fixture completeness before writing results. The NLHE corpus contains 31 hands, 6 players and 186 player-hand rows. The family corpus contains 7 hands, 10 players and 21 player-hand rows.

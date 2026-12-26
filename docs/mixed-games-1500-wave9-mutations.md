# Wave 9 mutation report

## Method and baseline

Each mutation is applied to one source file in a new detached temporary Git worktree. Original bytes are restored in a finally block after each run. The temporary worktree is removed after the campaign. No mutated source was committed or pushed.

The exact cumulative validation SHA `0e0c89e63aa10e080cc2cc60ab806a1fbecea2f1`
passed 258 baseline tests, including explicitly enabled Qt tests. No overlays
were needed. The heads-up mutation uses the current fixed-limit policy evaluation and
exercises the case of a third all-in player with one responsive opponent.

```sh
python tools/wave9_mutations.py --repo . --revision 0e0c89e63aa10e080cc2cc60ab806a1fbecea2f1 \
  --output /tmp/wave9-mutation-results.json
```

The runner uses the campaign Python environment and invokes pytest sequentially with QT_QPA_PLATFORM=offscreen, bytecode disabled and `-m ""` to include Qt. The JSON contains each selector, exit code, elapsed time and pytest output. A failed test is KILLED; a passing test is SURVIVED; a missing/duplicate anchor, collection failure or other unusable run is INVALID. EQUIVALENT is reserved for a separately justified semantic equivalence.

## Results

**25/25 new Wave 9 mutations killed. 20/20 replayed Wave 8 mutations killed.** No survivors, invalid runs or equivalence classifications in the final campaign. Earlier runs exposed a surviving previous-street mutation; the added end-to-end prefix regression now kills it.

| ID | Mutation | Status | Test selector |
| --- | --- | --- | --- |
| W9-01 | last round overwrites first | KILLED | `tests/test_wave9_draw_evidence.py` |
| W9-02 | first round overwrites last | KILLED | `tests/test_wave9_draw_evidence.py` |
| W9-03 | accept previous draw round | KILLED | `tests/test_wave9_draw_evidence.py` |
| W9-04 | accept future draw round | KILLED | `tests/test_wave9_draw_evidence.py` |
| W9-05 | ignore ambiguous draw | KILLED | `tests/test_wave9_draw_evidence.py` |
| W9-06 | unknown count becomes PAT | KILLED | `tests/test_wave9_draw_evidence.py`, `tests/test_wave8_opponent_identity.py` |
| W9-07 | zero discard becomes PAT | KILLED | `tests/test_wave9_draw_evidence.py`, `tests/test_wave9_research_reconciliation.py` |
| W9-08 | use folded opponent | KILLED | `tests/test_wave9_draw_evidence.py` |
| W9-09 | use wrong bettor | KILLED | `tests/test_wave9_fold_evidence.py` |
| W9-10 | only count winning check-raises | KILLED | `tests/test_draw_response_advantage.py` |
| W9-11 | exclude observed raises with unknown rights | KILLED | `tests/test_wave9_fold_evidence.py` |
| W9-12 | A5 inherits 27 rules | KILLED | `tests/test_wave9_a5_rules.py::test_a5_never_inherits_pokerstars_27_rules` |
| W9-13 | invent default cap | KILLED | `tests/test_fixed_limit_profiles.py` |
| W9-14 | one responder means heads-up | KILLED | `tests/test_wave9_fixed_limit_rights.py` |
| W9-15 | reverse advantage | KILLED | `tests/test_wave8_opponent_identity.py` |
| W9-16 | compare D3+ buckets | KILLED | `tests/test_wave8_opponent_identity.py` |
| W9-17 | drop unknown opponent | KILLED | `tests/test_wave9_research_reconciliation.py` |
| W9-18 | duplicate multiway decision | KILLED | `tests/test_wave9_research_reconciliation.py` |
| W9-19 | use site hand number as database key | KILLED | `tests/test_wave9_research_reconciliation.py` |
| W9-20 | disable persisted identity checks | KILLED | `tests/test_wave8_persisted_identity.py` |
| W9-21 | reuse previous street actions | KILLED | `tests/test_wave9_draw_batch.py::test_reconstructed_prefix_contains_only_prior_actions_on_current_street` |
| W9-22 | allow future source action | KILLED | `tests/test_wave9_draw_evidence.py` |
| W9-23 | pool rule versions | KILLED | `tests/test_draw_response_advantage.py` |
| W9-24 | reuse selection cache for another player | KILLED | `tests/test_wave8_filter_identity.py` |
| W9-25 | reverse batch action order | KILLED | `tests/test_wave9_draw_batch.py::test_batch_preserves_persisted_action_order` |
| W8-01 | open displayed hand id | KILLED | `tests/qt/test_gui_research_browser.py::test_draw_replay_loads_selected_database_hand_after_sort` |
| W8-02 | open external hand id | KILLED | `tests/qt/test_gui_research_browser.py::test_draw_replay_loads_selected_database_hand_after_sort` |
| W8-03 | accept invalid database key | KILLED | `tests/qt/test_gui_research_browser.py::test_draw_replay_rejects_missing_or_invalid_database_key` |
| W8-04 | first observation wins | KILLED | `tests/test_wave8_opponent_identity.py` |
| W8-05 | last observation wins | KILLED | `tests/test_wave8_opponent_identity.py` |
| W8-06 | ignore opponent identity | KILLED | `tests/test_wave8_opponent_identity.py` |
| W8-07 | reverse advantage | KILLED | `tests/test_wave8_opponent_identity.py` |
| W8-08 | equal becomes advantage | KILLED | `tests/test_wave8_opponent_identity.py` |
| W8-09 | ignore duplicate source draw | KILLED | `tests/test_wave9_draw_evidence.py` |
| W8-10 | missing count becomes PAT | KILLED | `tests/test_wave8_opponent_identity.py` |
| W8-11 | reject unknown raise rights | KILLED | `tests/test_wave9_fold_evidence.py` |
| W8-12 | accept explicitly illegal raise | KILLED | `tests/test_wave9_fold_evidence.py` |
| W8-13 | disable sequence check | KILLED | `tests/test_wave8_persisted_identity.py` |
| W8-14 | shift selection +1 | KILLED | `tests/test_wave8_filter_identity.py` |
| W8-15 | shift selection -1 | KILLED | `tests/test_wave8_filter_identity.py` |
| W8-16 | ignore persisted street | KILLED | `tests/test_wave8_persisted_identity.py` |
| W8-17 | ignore player in selected key | KILLED | `tests/test_wave8_filter_identity.py` |
| W8-18 | unknown rate becomes zero | KILLED | `tests/test_draw_advantage.py` |
| W8-19 | count unavailable twice | KILLED | `tests/test_research_draw_advantage.py` |
| W8-20 | multiply hero decision by pair count | KILLED | `tests/test_wave8_filter_identity.py` |

## Interpretation and limits

The Wave 8 mutations were adapted to the current source-evidence architecture. They exercise the same failure modes where the original implementation changed. Wave 9-24 models reuse of a cached selection under an incomplete player key by removing the player from the selection membership test. The current implementation does not maintain a separate per-player result cache.

These are targeted regression checks. They do not measure exhaustive mutation coverage or prove the absence of other defects. The original source is restored after every attempt.

# Wave 10 — campagne ciblée de mutations

Base de cette exécution `cf9428df4512e3860cba08c2899e3c8b802a8355`. Les empreintes attendues correspondent au cumul local `4831cef9f49b1bf97b93922d878f25cce666d237`. Les modules différents ou absents et les tests non disponibles sont marqués BLOCKED. Les copies temporaires sont supprimées après chaque essai.

Résultat sur cette base, 11 KILLED, 14 BLOCKED, 0 SURVIVED et 0 EQUIVALENT. Le cumul local a précédemment tué les 25 mutants. Cette campagne ciblée ne mesure pas une couverture exhaustive. Les 14 essais bloqués doivent être rejoués après intégration des dépendances.

Les changements, empreintes et tests figurent dans les [résultats JSON](wave10-mutation-results.json). Les références de production sont conservées sous forme d’empreintes SHA-256 dans le script.

| ID | Fonction ou module | Test prévu | Résultat | Durée (s) |
|---|---|---|---|---:|
| 01 | `classify_heads_up_draw_bet` | `test_opening_populations_are_hand_counted` | KILLED | 0.342 |
| 02 | `classify_heads_up_draw_bet` | `test_opening_populations_are_hand_counted` | KILLED | 0.362 |
| 03 | `compare_pair` | `test_multiway_decisions_and_pairs_have_different_grains` | KILLED | 0.371 |
| 04 | `estimate_draw_rate` | `test_unknown_unsupported_and_low_sample_rates_are_not_zero` | KILLED | 0.386 |
| 05 | `_source_fact` | `test_zero_discard_without_pat_evidence_is_invalid` | KILLED | 0.339 |
| 06 | `fpdb_3_legacy/draw_choice_origin.py` | `test_explicit_cause_requires_a_matching_observed_exchange` | BLOCKED | 0 |
| 07 | `fpdb_3_legacy/draw_evidence.py` | `test_native_fold_rejects_mismatched_evidence` | BLOCKED | 0 |
| 08 | `_read_sources` | `test_source_events_are_selected_by_player_and_round_in_any_order` | KILLED | 0.337 |
| 09 | `summarize_decisions` | `test_multiway_decisions_and_pairs_have_different_grains` | KILLED | 0.348 |
| 10 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_live_big_blind_is_counted_once_only_when_policy_requires` | BLOCKED | 0 |
| 11 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_live_big_blind_is_counted_once_only_when_policy_requires` | BLOCKED | 0 |
| 12 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_heads_up_transition_uses_configured_population_instant` | BLOCKED | 0 |
| 13 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_third_all_in_is_not_a_two_player_hand` | BLOCKED | 0 |
| 14 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_invalid_profile_and_unknown_cap_are_conservative` | BLOCKED | 0 |
| 15 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_unknown_short_all_in_threshold_cannot_grant_raise` | BLOCKED | 0 |
| 16 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_short_all_ins_do_not_reopen_without_explicit_cumulative_policy` | BLOCKED | 0 |
| 17 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_reopening_threshold_is_inclusive_and_independent_of_cap` | BLOCKED | 0 |
| 18 | `_future_source` | `test_future_source_cannot_change_a_past_decision` | KILLED | 0.346 |
| 19 | `fpdb_3_legacy/fixed_limit_profiles.py` | `test_a5_never_inherits_pokerstars_27_rules` | BLOCKED | 0 |
| 20 | `_fold_vs_pat_rejection_reason` | `test_observed_responses_keep_unknown_raise_rights_in_denominator` | KILLED | 0.401 |
| 21 | `_fold_vs_pat_rejection_reason` | `test_unsupported_variant_is_not_missing_bettor_evidence` | KILLED | 0.449 |
| 22 | `fpdb_3_legacy/research_draw_advantage.py` | `test_native_triple_draw_persisted_decisions` | BLOCKED | 0 |
| 23 | `fpdb_3_legacy/fixed_limit_eligibility.py` | `test_call_is_legal_but_raise_is_not_when_only_opponent_is_all_in` | BLOCKED | 0 |
| 24 | `_raise_rights_gate` | `test_observed_raise_does_not_prove_raise_eligibility` | KILLED | 0.41 |
| 25 | `fpdb_3_legacy/draw_choice_origin.py` | `test_observed_pat_is_unchanged_when_only_cause_changes` | BLOCKED | 0 |

## Dépendances et reproduction

Les mutations de droits, plafonds et blindes dépendent de [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570). Les contrôles natifs et les tests correspondants dépendent de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571). Les mutations d’origine du PAT dépendent de [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568). Les empreintes de certains modules partagés requièrent le cumul complet. Après intégration, vérifier les différences de source avant de renouveler les empreintes et les résultats.

~~~sh
uv run --no-sync python tools/wave10_draw_mutations.py --output /tmp/wave10-mutation-results.json
~~~

Un code de sortie non nul signale un mutant bloqué ou survivant. Un échec de collecte ou d’import ne compte pas comme un mutant tué.

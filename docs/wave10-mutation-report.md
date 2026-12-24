# Wave 10 — campagne ciblée de mutations

Révision de départ de cette exécution `a75fc5ee8bc96664457b703fcce6babcc007be62`. Les empreintes attendues correspondent au cumul local `ece67b840b8c047a4a1e93f2d630cc59f55db196`. Les modules différents ou absents et les tests non disponibles sont marqués BLOCKED.

Résultat de cette exécution, 25 KILLED, 0 BLOCKED, 0 SURVIVED et 0 EQUIVALENT.

Seule une assertion échouant dans un test compte comme mutation tuée. Les erreurs de collecte, de préparation, de nettoyage et les exceptions inattendues bloquent le résultat. Cette campagne ciblée ne mesure pas une couverture exhaustive.

Les changements et empreintes figurent dans les [résultats JSON](wave10-mutation-results.json).

| ID | Test prévu | Résultat | Durée (s) | Motif du blocage |
|---|---|---|---:|---|
| 01 | test_opening_populations_are_hand_counted | KILLED | 0.58 |  |
| 02 | test_opening_populations_are_hand_counted | KILLED | 0.392 |  |
| 03 | test_multiway_decisions_and_pairs_have_different_grains | KILLED | 0.365 |  |
| 04 | test_unknown_unsupported_and_low_sample_rates_are_not_zero | KILLED | 0.381 |  |
| 05 | test_zero_discard_without_pat_evidence_is_invalid | KILLED | 0.367 |  |
| 06 | test_explicit_cause_requires_a_matching_observed_exchange | KILLED | 0.691 |  |
| 07 | test_native_fold_rejects_mismatched_evidence | KILLED | 0.874 |  |
| 08 | test_source_events_are_selected_by_player_and_round_in_any_order | KILLED | 0.424 |  |
| 09 | test_multiway_decisions_and_pairs_have_different_grains | KILLED | 0.394 |  |
| 10 | test_live_big_blind_is_counted_once_only_when_policy_requires | KILLED | 0.394 |  |
| 11 | test_live_big_blind_is_counted_once_only_when_policy_requires | KILLED | 0.379 |  |
| 12 | test_heads_up_transition_uses_configured_population_instant | KILLED | 0.406 |  |
| 13 | test_third_all_in_is_not_a_two_player_hand | KILLED | 0.381 |  |
| 14 | test_invalid_profile_and_unknown_cap_are_conservative | KILLED | 0.374 |  |
| 15 | test_unknown_short_all_in_threshold_cannot_grant_raise | KILLED | 0.383 |  |
| 16 | test_short_all_ins_do_not_reopen_without_explicit_cumulative_policy | KILLED | 0.366 |  |
| 17 | test_reopening_threshold_is_inclusive_and_independent_of_cap | KILLED | 0.364 |  |
| 18 | test_future_source_cannot_change_a_past_decision | KILLED | 0.384 |  |
| 19 | test_a5_never_inherits_pokerstars_27_rules | KILLED | 0.37 |  |
| 20 | test_observed_responses_keep_unknown_raise_rights_in_denominator | KILLED | 0.494 |  |
| 21 | test_unsupported_variant_is_not_missing_bettor_evidence | KILLED | 0.378 |  |
| 22 | test_native_triple_draw_persisted_decisions | KILLED | 2.847 |  |
| 23 | test_call_is_legal_but_raise_is_not_when_only_opponent_is_all_in | KILLED | 0.437 |  |
| 24 | test_observed_raise_does_not_prove_raise_eligibility | KILLED | 0.392 |  |
| 25 | test_observed_pat_is_unchanged_when_only_cause_changes | KILLED | 0.368 |  |

## Dépendances et reproduction

Les politiques de plafonds et de blindes dépendent de [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570). Les contrôles natifs dépendent de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571). Les mutations d’origine du PAT dépendent de [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568). Après intégration, vérifier les sources avant de renouveler les empreintes et les résultats.

~~~sh
uv run --no-sync python tools/wave10_draw_mutations.py --output /tmp/wave10-mutation-results.json --report /tmp/wave10-mutation-report.md
~~~

Un code de sortie non nul signale un mutant bloqué ou survivant.

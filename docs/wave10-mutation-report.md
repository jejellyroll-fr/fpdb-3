# Wave 10 — campagne ciblée de mutations

Référence cumulative locale `b3153c8276bad7b6ba76b90a5dd1df6eb62597a9`. Chaque mutation est appliquée à une copie temporaire du module, chargée dans un processus indépendant. Le script vérifie les empreintes SHA-256 des modules de référence, intégrées au script. Le SHA Git indiqué provient de l’intégration locale et reste provisoire jusqu’à publication. Les copies sont supprimées à la fin de chaque essai.

Résultat final, 25 KILLED, 0 SURVIVED, 0 EQUIVALENT et 0 BLOCKED. Les 25 injections couvrent les défauts demandés. Cette campagne ciblée ne mesure pas une couverture exhaustive.

La première exécution a révélé trois cas insuffisamment testés (05, 15, 24) et une injection invalide (10). Des tests explicites ont été ajoutés pour les trois cas. L’injection 10 a été corrigée. La seconde exécution complète a tué les 25 mutants.

Les changements exacts, fonctions, tests en échec, empreintes et durées figurent dans les [résultats JSON](wave10-mutation-results.json). Les noms de tests ci-dessous renvoient aux fichiers indiqués dans ce JSON.

| ID | Mutation | Fonction | Test responsable | Résultat | Durée (s) |
|---|---|---|---|---|---:|
| 01 | Inverser avantage et désavantage | `classify_heads_up_draw_bet` | `test_opening_populations_are_hand_counted` | KILLED | 0.445 |
| 02 | Remplacer < par <= | `classify_heads_up_draw_bet` | `test_opening_populations_are_hand_counted` | KILLED | 0.291 |
| 03 | Confondre D3 et D4 | `compare_pair` | `test_multiway_decisions_and_pairs_have_different_grains` | KILLED | 0.288 |
| 04 | Convertir UNKNOWN en zéro | `estimate_draw_rate` | `test_unknown_unsupported_and_low_sample_rates_are_not_zero` | KILLED | 0.295 |
| 05 | Convertir un tirage absent en PAT | `_source_fact` | `test_zero_discard_without_pat_evidence_is_invalid` | KILLED | 0.292 |
| 06 | Convertir un PAT automatique en volontaire | `_origin_for_evidence` | `test_explicit_cause_requires_a_matching_observed_exchange` | KILLED | 0.302 |
| 07 | Supprimer la vérification du round | `_valid_round` | `test_native_fold_rejects_mismatched_evidence` | KILLED | 0.732 |
| 08 | Utiliser le mauvais adversaire | `_read_sources` | `test_source_events_are_selected_by_player_and_round_in_any_order` | KILLED | 0.279 |
| 09 | Dupliquer le dénominateur multiway | `summarize_decisions` | `test_multiway_decisions_and_pairs_have_different_grains` | KILLED | 0.278 |
| 10 | Compter deux fois la big blind | `_apply_forced_post` | `test_live_big_blind_is_counted_once_only_when_policy_requires` | KILLED | 0.287 |
| 11 | Supprimer la big blind du profil | `_apply_forced_post` | `test_live_big_blind_is_counted_once_only_when_policy_requires` | KILLED | 0.307 |
| 12 | Utiliser la population courante | `_heads_up_exception` | `test_heads_up_transition_uses_configured_population_instant` | KILLED | 0.295 |
| 13 | Assimiler un seul répondant à un heads-up | `_heads_up_exception` | `test_third_all_in_is_not_a_two_player_hand` | KILLED | 0.285 |
| 14 | Présumer un plafond par défaut | `_cap_allows_raise` | `test_invalid_profile_and_unknown_cap_are_conservative` | KILLED | 0.286 |
| 15 | Présumer une réouverture à 50 % | `_action_reopened` | `test_unknown_short_all_in_threshold_cannot_grant_raise` | KILLED | 0.288 |
| 16 | Cumuler automatiquement les short all-ins | `_action_reopened` | `test_short_all_ins_do_not_reopen_without_explicit_cumulative_policy` | KILLED | 0.288 |
| 17 | Supprimer la vérification des droits individuels | `_raise_eligibility` | `test_reopening_threshold_is_inclusive_and_independent_of_cap` | KILLED | 0.29 |
| 18 | Inclure une action future dans le contexte | `_future_source` | `test_future_source_cannot_change_a_past_decision` | KILLED | 0.304 |
| 19 | Appliquer le profil 2-7 à A-5 | `resolve_fixed_limit_profile` | `test_a5_never_inherits_pokerstars_27_rules` | KILLED | 0.295 |
| 20 | Supprimer les raises observés du dénominateur Fold vs Pat | `_fold_vs_pat_rejection_reason` | `test_observed_responses_keep_unknown_raise_rights_in_denominator` | KILLED | 0.302 |
| 21 | Confondre variante non supportée et observation inconnue | `_fold_vs_pat_rejection_reason` | `test_unsupported_variant_is_not_missing_bettor_evidence` | KILLED | 0.282 |
| 22 | Utiliser l’identifiant externe comme clé DB | `_decision_ledger_rows` | `test_native_triple_draw_persisted_decisions` | KILLED | 0.839 |
| 23 | Créer une opportunité sans répondant | `_raise_eligibility` | `test_call_is_legal_but_raise_is_not_when_only_opponent_is_all_in` | KILLED | 0.29 |
| 24 | Déduire la légalité d’une relance observée | `_raise_rights_gate` | `test_observed_raise_does_not_prove_raise_eligibility` | KILLED | 0.276 |
| 25 | Altérer le compte observé selon l’origine du PAT | `result` | `test_observed_pat_is_unchanged_when_only_cause_changes` | KILLED | 0.281 |

## Reproduction

Depuis la racine du dépôt, avec l’environnement uv de test et le SHA de référence disponible dans Git

~~~sh
uv run --no-sync python tools/wave10_draw_mutations.py --output /tmp/wave10-mutation-results.json
~~~

Les durées varient selon la machine. Un échec de collecte ou d’import est BLOCKED et ne compte pas comme un mutant tué. Le script retourne un code non nul si une mutation survit ou reste bloquée.

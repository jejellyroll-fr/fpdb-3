# #2194 — preuves du parcours Qt

Les captures proviennent de widgets exécutés sur des historiques synthétiques du dépôt. Elles ne contiennent aucun historique utilisateur. Les fichiers JSON donnent les dimensions logiques, le rectangle du bouton, la géométrie disponible et le facteur de pixels.

| État | Capture | Fenêtre logique |
| --- | --- | --- |
| Base `c62d1c0ca` (dialogue identique à `2f1a6751b`) | [Avant](before.png) | 1000 × 927 pour 1000 × 650 demandé |
| Base intégrée `5eb938dbc` après #2233 | [Avant complément](integrated-before.png) | 1000 × 650 |
| Aperçu | [Aperçu](preview.png) | 1000 × 650 |
| Comparaison locale | [Comparaison](comparison.png) | 1000 × 650 |
| Volet compact | [Compact](compact.png) | 640 × 680 |
| Revue avant écriture | [Export](export.png) | 1000 × 650 |

Qt Cocoa sur macOS : écran disponible 1512 × 859, DPR 2. Le bouton de fermeture de la base commence à y=875 dans une fenêtre trop haute ; le bouton principal après correction commence à y=598 (aperçu et export) ou y=628 (compact). La présence du Dock à l’écran n’a pas été vérifiée visuellement. Windows, Linux et les paquets installés restent à vérifier.

Reproduction depuis la racine :

```sh
QT_QPA_PLATFORM=cocoa python tools/capture_hh_review_2194.py --out docs/qa/2194 --fr
```

Pour l’état initial, extraire le script depuis le commit du correctif avec `git show <commit>:tools/capture_hh_review_2194.py > /tmp/capture_hh_review_2194.py`. Depuis le checkout de la base, lancer `QT_QPA_PLATFORM=cocoa PYTHONPATH=. python /tmp/capture_hh_review_2194.py --baseline --out /tmp/hh-baseline`. Les tests de disposition sont dans `tests/qt/test_hh_compact_layout_2194.py` et `tests/qt/test_hh_review_gaps_2194.py`.

## Correspondance des critères

| Critère | Vérification |
| --- | --- |
| Tailles, langues, thèmes, clavier et redimensionnements | `test_layout_matrix`, `test_primary_action_inside_window_after_resize`, `test_compact_layout_preserves_review_and_hides_original` ; captures ci-dessus |
| Accessibilité des actions avec un nom long | `test_long_filename_keeps_footer_reachable` ; vérification native Windows/Linux et des paquets installés encore requise |
| Dossiers, retrait et sources intactes | `test_folder_can_be_pruned_individually`, `test_opening_sample_preserves_real_selection` |
| Comparaison, alignement, Unicode | `test_deactivation_clears_original_and_presentation_does_not_reparse`, `test_original_review_aligns_removed_chat_and_uses_validated_snapshot`, `test_preview_pages_do_not_drop_unicode`, `test_deleted_lines_are_aligned_across_pages` |
| Jobs remplacés, annulation et fermeture | `test_late_result_cannot_replace_current_preview`, `test_cancelled_completion_cannot_authorize_review`, `test_close_during_processing_cancels_without_publishing` |
| Destination, approbation et ZIP développeur | `test_destination_change_revokes_approval`, `test_incomplete_result_cannot_save_even_by_direct_call`, `test_developer_cannot_export_zip_even_by_direct_call` |
| Worker HORSE et 8-Game | `test_synthetic_rotation_exports_reviewed_bytes`, `test_source_changed_after_approval_cannot_publish`, `test_staged_output_changed_during_read_is_rejected` |

## Sensibilité des tests

Sur une copie isolée, cinq mutations temporaires ont chacune fait échouer le test associé : pied repoussé (`test_primary_action_inside_window_after_resize`), résultat périmé accepté (`test_late_result_cannot_replace_current_preview`), original conservé après désactivation (`test_deactivation_clears_original_and_presentation_does_not_reparse`), accord conservé après changement de destination (`test_destination_change_revokes_approval`), ZIP développeur autorisé (`test_developer_cannot_export_zip_even_by_direct_call`). La copie a été restaurée après chaque série.

## Résultats locaux

Sur la base `5eb938dbc`, la suite ciblée a donné 238 réussites, 13 échecs et 5 erreurs ; avec le correctif, 278 réussites, 10 échecs et 5 erreurs. Aucun test ignoré. Les 10 échecs et 5 erreurs restants concernent les tests de sauvegarde déjà en échec sur la base. Les trois autres échecs de la base concernent la sélection, le surlignage et un délai du test de thème compact.

Les 46 tests Qt de disposition et de revue ont réussi sous Cocoa et hors écran avec `QT_SCALE_FACTOR=2`. Ruff passe sur les fichiers modifiés ; le contrôle global conserve une erreur d’import hors périmètre. Mypy signale 12 erreurs sur le correctif contre 14 sur la base, dans des modules hors périmètre pour les 12 restantes. Pyright, gettext, inventaire et liens passent.

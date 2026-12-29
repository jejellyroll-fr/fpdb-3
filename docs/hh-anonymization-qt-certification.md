# Isolation Qt des lots · #1626

## Exécution depuis les sources

Révision `f6bf8438d061f65c9982996632d996f77f790d6b`, macOS,
Python 3.13.13, PySide6 6.12.1. Les 26 tests Qt ont réussi avec
`python -m pytest -q -m qt tests/test_hh_batch_qt.py tests/test_hh_batch_qt_privacy.py`.
Les 183 tests de lancement, CLI, moteur et isolation ont réussi avec
`python -m pytest -q tests/test_subprocess_launch.py tests/test_anonymize_hh.py tests/test_hh_batch_engine.py tests/test_hh_batch_isolation.py`.

Les tests Qt utilisent de vrais processus et signaux. Les modes `double-*`
injectent des incidents déterministes dans un moteur de test. Les modes
`real-*` exécutent aussi les étapes métier sur des mains synthétiques.

| Cas | Test dans `tests/test_hh_batch_qt.py` | Portée observée |
| --- | --- | --- |
| C01 | `test_c01_live_import_while_worker_collects` | Import réel concurrent, collecte suspendue |
| C02 | `test_c02_two_batches_finish_in_either_order` | Deux workers, deux ordres, moteur simulé |
| C03 | `test_c03_exception_after_collection_is_redacted` | Exception injectée, erreur expurgée |
| C04 | `test_c04_cancel_at_each_phase` | Annulation à cinq phases, sources et mapping préservés |
| C05 | `test_c05_kill_worker_during_partial_write` | Arrêt du processus pendant l’écriture |
| C06 | `test_c06_inactive_cash_seat_is_masked` | Parseur réel, transformation simulée |
| C07 | `test_c07_live_error_history_is_unchanged` | Historique et décisions de reprise du parent |
| C08 | `test_c08_no_marker_in_status_or_failure` | Marqueurs absents des statuts et fichiers inspectés |
| C09 | `test_c09_real_source_worker_dispatch_fails_closed_or_validates` | Lancement réel depuis les sources |
| C10 | `test_c10_repeated_success_failure_cancel_and_retry` | Succès, erreur, annulation et arrêt répétés |
| C11 | `test_c11_collision_does_not_affect_another_job` | Collision injectée dans un worker isolé |
| C12 | `test_c12_parent_method_identity_across_lifecycle` | Identité de `Hand.addPlayer` aux points contrôlés |

`test_real_engine_qprocess_overlap_and_save`,
`test_real_engine_cancel_at_each_phase` et
`test_real_engine_failure_during_parse_is_private_and_does_not_change_live_retry`
complètent la matrice avec le moteur réel. `tests/test_hh_batch_qt_privacy.py`
vérifie les marqueurs sur les surfaces publiques du worker réel.

## Paquets

Cette exécution ne certifie aucun paquet Windows ou Linux. Le smoke empaqueté
est exécuté par la construction PyInstaller dans `.github/workflows/ci.yml` via
`tools/hh_wave3_frozen_smoke.py`. La reprise Windows est suivie dans #1751.
Vérifier les résultats des builds concernés avant de conclure sur ces plateformes.

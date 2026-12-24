# Mixed Games — Draw Advantage, Wave 8

## Périmètre et décision

Base de la campagne : PR #1544 à `8898293fa8b0b9acbae1dc09379b63f131f98f8e`. La cible a avancé de `bdc8e43f` à `454df322` ; elle a été intégrée en conservant les ajouts Qt des deux branches. Les corrections restent ciblées sur la population, les identités et la lecture du ledger. #1500 reste ouvert : les règles PokerStars de #1548 et le profil A-5 de #1549 ne sont pas certifiés.

## Observations et reproductions

| Revue | Avant | Cause et correction | Preuve |
|---|---|---|---|
| 5043546758 | `Hands.id=81`, numéro externe `90001` : le ledger envoyait 90001 au Replayer. | La cellule affichée servait de clé. Le ledger et la matrice conservent la clé interne dans le rôle Qt ; une clé absente ou invalide n’ouvre rien. | Tests Qt de chargement réel, plusieurs mains et tri. |
| 5043546741 | Une action persistée non restaurée décale les numéros suivants. | La séquence reconstruite est comparée aux lignes persistées (main, joueur, numéros, street, type, montants et all-in) avant filtrage. Une divergence exclut la main et trace la raison. Le type 18 existe pour le littéral `allin` ; les all-in normalisés peuvent aussi être des calls, bets ou raises. | `test_wave8_persisted_identity.py`, import et SQLite synthétiques. |
| 5043546750 | Héros D1, adversaire actif B D2, C PAT : l’ordre B/C pouvait inverser l’avantage. | Validation et comparaison utilisent la même observation unique de B. Les doublons restent ambigus. | `test_wave8_opponent_identity.py` : 7 échecs avant correction, puis succès. |
| 5043546734 | 40 folds, 40 calls, 20 raises : exclure les raises à droits inconnus donnait 40/80 = 50 %. | Fold vs Pat mesure la réponse observée à une mise initiale d’un joueur PAT. Les raises observés restent au dénominateur si les droits sont inconnus ; une contradiction explicite reste UNKNOWN. Les métriques de relance et check-raise exigent leurs propres opportunités légales. | `test_wave8_fold_contract.py` : 40/100 = 40 % sur 100 mains persistées, avec et sans cap de fixture ; la mutation ancienne échoue. |

Le contrat de #1457 distingue les définitions publiées des règles de salle. Le calcul Fold vs Pat est recomposé depuis les actions ; aucun compteur historique n’est réécrit. #1548 devra préserver ce contrat lorsque le profil sera complété. Une définition déjà publiée avec un autre sens nécessiterait une version distincte.

## Oracle et validation

L’oracle Wave 8 utilise des attentes calculées indépendamment pour les sept métriques ; il vérifie notamment permutations, doublons, partitions, droits inconnus, règles et invariance au futur. Les oracles Wave 6 et 7 sont conservés. Les tests de sélection et de replay complètent les propriétés de l’oracle.

Les limites de certification restent explicites : les droits non établis produisent UNKNOWN. Les données A-5 ne reçoivent pas le profil 2-7. Un échantillon insuffisant reste distinct d’un zéro observé.

## Mutations

Les mutations sont appliquées et restaurées dans un espace isolé sur le candidat `4a42cdf02`. Les ajouts ultérieurs portent sur les tests. Les commandes Qt utilisent `-m qt` et le rendu hors écran. Les résultats ci-dessous correspondent aux exécutions réelles.

| Mutation | Test detecting it | Result | Justification |
|---|---|---|---|
| M01 use displayed hand_id | test_draw_replay_loads_selected_database_hand_after_sort | Killed | Wrong hand opened. |
| M02 use site_hand_id | test_draw_replay_loads_selected_database_hand_after_sort | Killed | External key does not identify the expected stored hand. |
| M03 remove integer/positive key validation | test_draw_replay_rejects_missing_or_invalid_database_key | Killed | Invalid key sent to replay. |
| M04 classify first observation | test_wave8_opponent_identity | Killed | Permutation reversed advantage. |
| M05 classify last observation | test_wave8_opponent_identity | Killed | Permutation reversed advantage. |
| M06 ignore opponent identity | test_wave8_opponent_identity | Killed | Unrelated observations made valid evidence ambiguous. |
| M07 reverse advantage | test_wave8_opponent_identity | Killed | Wrong comparison cell. |
| M08 replace < with <= | test_wave8_opponent_identity | Killed | Equal draws classified as advantage. |
| M09 ignore duplicate observations | test_wave8_opponent_identity | Killed | Duplicate evidence became eligible. |
| M10 replace missing count by PAT | test_wave8_opponent_identity | Killed | Missing observation became eligible. |
| M11 reject unknown raise rights | test_observed_raise_to_pat_bet_counts_as_fold_metric_response | Killed | Recorded raise incorrectly excluded. |
| M12 accept explicit illegal raise | test_observed_raise_to_pat_bet_counts_as_fold_metric_response | Killed | Contradictory action incorrectly eligible. |
| M13 disable sequence comparison | test_unrestored_persisted_action_cannot_shift_selected_decisions | Killed | Corrupted persisted sequence was accepted. |
| M14 shift selected action +1 | test_research_draw_population | Killed | Filtered player population disappeared or changed. |
| M15 shift selected action -1 | test_research_draw_population | Killed | Filtered player population disappeared or changed. |
| M16 omit street from sequence comparison | test_each_reconstructed_identity_component_is_checked[street-1] | Killed | Wrong street was accepted. |
| M17 ignore player in selected action key | test_selected_action_number_cannot_select_another_player | Killed | Original population tests survived. New synthetic collision test detected the additional player. |
| M18 replace unknown rate by zero | test_unknown_unsupported_and_low_sample_rates_are_not_zero | Killed | Unknown became 0.0. |
| M19 count unavailable twice | test_unavailable_loader_candidate_is_counted_once_and_logged_safely | Killed | Exclusion count became 2. |
| M20 multiply multiway counts by pair count | test_multiway_matrix_counts_the_hero_decision_once | Killed | One decision with two opponents was counted twice. |

## Certification des sept statistiques

| Statistique | Production | Fixture et couverture | Limite | Verdict |
|---|---|---|---|---|
| Bet Draw Advantage | Conditionnelle | Comparaison exacte, oracle et ledger | Droits et tirages connus requis | Partiel |
| Bet Draw Disadvantage | Conditionnelle | Comparaison stricte, oracle et ledger | Droits et tirages connus requis | Partiel |
| Bet Equal Draw | Conditionnelle | Égalité exacte, oracle et ledger | Droits et tirages connus requis | Partiel |
| Bet Pat vs Draw | Conditionnelle | PAT explicite contre tirage connu | PAT ne peut pas être déduit d’une absence | Partiel |
| Fold vs Pat | Réponses observées admissibles | 40/100 persistées, droits inconnus ou cap de fixture | Contexte PAT et mise initiale requis | Partiel |
| Raise Pat vs Draw | UNKNOWN si droits non établis | Fixture de cap et oracle | #1548 | Non certifié en production |
| Check-Raise Draw Disadvantage | UNKNOWN si droits non établis | Fixture de réouverture et oracle | #1548 | Non certifié en production |

Les variantes A-5 restent distinctes et dépendantes de #1549. Une opportunité absente, une preuve inconnue et un taux observé nul restent distincts.

## Validation locale

- Sélection Research, Draw, Analytics, règles et oracles : 589 réussis, 7 ignorés. Les suites se recouvrant ne sont pas additionnées.
- Qt Research Browser et Wave 8 : 79 réussis sur macOS, Qt 6.11.1 hors écran. Double-clic réel après tri et filtrage ; clé interne distincte du numéro externe, clé absente ou invalide et main indisponible.
- Captures synthétiques EN/FR à 1280 × 720, ledger à 1040 × 420. Les colonnes d’identité de la matrice s’adaptent à leur contenu et les en-têtes traduits gardent leur largeur minimale. Les versions de règles longues peuvent être tronquées ; les infobulles donnent accès au texte. Le défilement horizontal reste disponible. Les noms canoniques des métriques et états restent en anglais. Aucun contrôle visuel natif Windows/Linux n’est revendiqué.
- Audit indépendant : 289 réussis, 2 ignorés, puis 16 réussis sur les contrôles de steal et l’oracle VPIP/PFR/open limp. La requête des actions conserve son unique consommateur ; les champs ajoutés n’ajoutent aucun aller-retour SQL.
- Ruff, compilation Python, `update_pot.py --check`, compilation des traductions et contrôle du diff Wave 8 réussis. Mypy 3.12 passe sur les quatre modules hors GUI ; les quatre diagnostics GUI avec PySide installé étaient déjà présents sur la base. Le mypy configuré pour 3.11 rencontre une syntaxe NumPy 3.12 dans cet environnement local ; la CI du dépôt reste le contrôle de référence.
- Contrôle des chemins et recherche de motifs de secrets dans le diff : aucun chemin propre à PT4, aucune clé privée, jeton GitHub, clé AWS ou affectation de mot de passe détectés. Aucune base ni aucun service PT4 utilisé.

## Base de données

Sur des instances temporaires dédiées, les essais synthétiques SQLite, PostgreSQL 16.16 et MariaDB 13.1.2 ont comparé import initial, import incrémental, réimport et reconstruction de cache. Les empreintes des taux, ledger et matrice sont identiques entre moteurs et avec la base. Une corruption de `streetActionNo` exclut la main ; sa restauration rétablit les résultats. Les instances et répertoires créés pour ces essais ont été arrêtés et retirés. MySQL 8.4 exact n’a pas été exécuté localement.

Sur 1, 10 et 40 mains, le nombre de SELECT est respectivement 9, 81 et 321 sur la base et le candidat. À 40 mains, le pic tracé passe de 14 732 572 à 14 747 572 octets (+0,10 %). Le benchmark séparé donne une médiane de 29,482 ms contre 30,493 ms et un p95 de 38,648 ms contre 34,222 ms ; ces mesures courtes ne démontrent pas un gain de performance.

## Décision de livraison

Les correctifs fonctionnels, les contrôles locaux et les limites de certification sont documentés ci-dessus. La fusion exige la CI réussie du dernier SHA, la résolution individuelle des revues et l’absence de conflit sur `development`. #1500, #1494, #1548 et #1549 restent ouverts tant que leurs critères propres ne sont pas démontrés.

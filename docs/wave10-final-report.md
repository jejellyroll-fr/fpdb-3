# Mixed Games Wave 10 — rapport de campagne

## A. Synthèse

Verdict partiel. Les contrats génériques et les preuves ciblées sont disponibles
dans l’intégration cumulative. La certification de production reste ouverte.
Dix agents ont été lancés en vagues, avec trois enfants et l’orchestrateur au
maximum. La référence initiale de development est
`468d6683b1bcf8c81cd861b2ee5cef947df723b9`. Le
[manifeste](wave10-execution-manifest.json) indique la référence cumulative,
la révision de development et les résultats des contrôles. Neuf PR ont été
créées et deux PR existantes corrigées. Les fusions réalisées et les décisions
figurent dans le [rapport de fusion](wave10-merge-report.md). Aucune issue
globale n’est clôturée sur la seule base de ces travaux.

Cinq PR fonctionnelles et une PR de CI ont été fusionnées par squash. Les PR fonctionnelles comprennent #1567 à
`b6020fe8bbfa41374e5d94a6386b8fe8d27776b0`, #1568 à
`562441914280c0db88ce4713af32ebc53e8c74b5`, #1561 à
`11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3` et #1570 à
`07e4ad6e20a4b96e81e77bdc1a9afa890acb64fd`. Les 94 tests du moteur
ont réussi sur le SHA intégré de #1570. #1572 a été fusionnée à `1f5a36d2d9f6e68afc326380f3bed30b8d03f1ea` et ses 105 tests ciblés ont réussi. La correction CI #1624 a été fusionnée à `81d621243cce1d73fa20b840c0b578907c4925a3`. Les exécutions CI post-fusion ont été remplacées ou annulées lors des avancées de development. Les tests critiques ont été exécutés localement sur les SHA intégrés.

La suite complète hors PT4, Qt, performance et manuel a réussi 20 504 tests sur la révision stable `40fb616c1cc6f48e3b5e857dd892e3bab83a4331`, avec 102 ignorés, un échec attendu et 3 835 désélectionnés. Les corrections ultérieures et le moteur Fixed Limit ont été vérifiés par 413 tests ciblés sur le cumul actualisé. La suite complète n’a pas été répétée après ces derniers changements.

La révision stable `23ad3f766692f68e42c8b9da53c9136046fa71b4` intègre
development `807f38534fb2417790a3a42173d463cee8aa49c6`. Les contrôles ciblés
sur cette révision ont réussi 612 tests non graphiques et 242 tests Qt, avec
respectivement quatre et un tests ignorés. Les suites se recouvrent.

## B. Missions

Le [bilan des dix agents](wave10-agent-status.md) donne les résultats, tests,
preuves et limites de chaque mission. Les suites ciblées se recouvrent.

## C. Issues

Toutes les issues ci-dessous étaient ouvertes au départ et restent ouvertes
tant que leurs critères complets ne sont pas démontrés.

| Issue | Résultat Wave 10 | Reste et décision |
|---|---|---|
| #1494 | Contrats et preuves Mixed Games enrichis | Épic ouvert, périmètre global incomplet |
| #1457 | Compatibilité et tests ciblés conservés | Certification globale du versionnement à poursuivre |
| #1459 | Parité, non-régression et QA ciblées | Audit visuel global en échec, couverture et MySQL incomplets |
| #1495 | Réconciliation des décisions et droits testée | Preuves natives des droits encore partielles |
| #1498 | Contexte pré-action et droits individuels testés | Règles des rooms incomplètes |
| #1499 | Distributions et conservation des comptes testées | Couverture native supplémentaire nécessaire |
| #1500 | Sept contrats synthétiques, deux mains natives partielles | Pas de L5, droits non établis |
| #1548 | Sources officielles et historiques distinguées dans [le registre](mixed-games-wave10-rule-evidence.md) | Règles cash .COM de cap et réouverture inconnues |
| #1549 | Candidat A-5 Phenom versionné | Activation bloquée par les preuves de format, date et droits |
| #1556 | Moteur générique de cap, timing et réouverture testé | Politiques de room inconnues conservées |
| #1557 | Deux mains A-5 annotées, import et replay ciblés | Animation et positions du replay non vérifiées |
| #1558 | Parseur FL borné, tests synthétiques et navigation | Exports natifs autorisés et formats complémentaires requis |
| #1559 | Origine volontaire, automatique et inconnue séparées | Adaptateur natif de cause non vérifié |
| #1504, #1508 | Contrats existants conservés dans les tests | Aucun nouveau critère global de clôture démontré |

Les PR et leurs bases sont indiquées dans le [tableau des reviews](wave10-pr-review-matrix.md).

Le contrôle Ruff utilisé par la CI réussit. Le contrôle facultatif de formatage
sur tout le dépôt signale 427 fichiers historiques à reformater. Les nouveaux
fichiers Python de cette campagne sont formatés. Les fichiers historiques
concernés présentaient déjà des écarts sur development.

## D. Sept statistiques

Les résultats synthétiques L2 sont identiques dans les variantes A-5 et 2-7
Triple Draw sous le profil `synthetic-wave10-v1`. Les dénominateurs comptent
des décisions joueur, même en présence de plusieurs adversaires.

| Statistique | Numérateur et dénominateur | Résultat L2 | Preuve native |
|---|---|---:|---|
| Bet Draw Advantage | Mises / ouvertures légales avec moins de cartes | 2/4 | Droits inconnus, L2 |
| Bet Draw Disadvantage | Mises / ouvertures légales avec plus de cartes | 1/2 | Droits inconnus, L2 |
| Bet Equal Draw | Mises / ouvertures légales à égalité exacte | 1/2 | Droits inconnus, L2 |
| Bet Pat vs Draw | Mises / ouvertures légales PAT contre tirage positif | 1/2 | Droits inconnus, L2 |
| Fold vs Pat | Folds / réponses observées face à une mise PAT | 40/100 | KingsClub round 3, observation 1/1 |
| Raise Pat vs Draw | Raises légaux / réponses avec droit prouvé | 1/3 | Droits inconnus, L2 |
| Check-Raise Draw Disadvantage | Check-raises légaux / situations avec droit prouvé | 1/3 | Droits inconnus, L2 |

Pour Merge, le zéro XML ne démontre pas un PAT explicite. Les droits inconnus
restent UNKNOWN, et aucun taux ne résulte d’un dénominateur nul. Les actions
observées, notamment les raises, ne prouvent pas à elles seules la légalité.
Voir [la certification détaillée](wave10-statistical-certification.md) et
[les 42 comparaisons](wave10-statistical-diff.csv).

## E. Règles

| Room | Source consultée le 24 décembre 2026 | Preuve et décision |
|---|---|---|
| PokerStars.COM | [Règles 2-7](https://www.pokerstars.com/poker/games/draw/2-7/) et [Learn](https://www.pokerstars.com/poker/learn/strategies/intro-2-7-triple-draw/) | Variante établie, cap et réouverture cash actuels inconnus |
| PokerStars DE et tournois | [École DE](https://www.pokerstars.de/poker/learn/lesson/deuce-to-seven-triple-draw-regeln/) et [règles tournoi](https://www.pokerstars.com/poker/tournaments/rules/) | Sources de comparaison, portée distincte |
| Phenom | [Règles Draw](https://phenompoker.com/rules/draw/) et [conditions](https://phenompoker.com/terms-of-service) | Cap et timing documentés, réouverture et date d’effet inconnues, candidat inactif |

La [matrice des règles](mixed-games-wave10-rule-evidence.md) précise les
observations historiques, les juridictions et les propriétés non établies.
Aucun opérateur n’a été contacté.

## F. Corpus

L’[inventaire](wave10-native-corpus.csv) recense 146 fichiers candidats.
Il contient 142 entrées à preuve insuffisante, deux doublons et deux mains
natives partiellement vérifiées. Ces deux mains représentent dix joueurs
distribués, 14 événements de tirage et 20 décisions de mise post-tirage.
Le [registre](wave10-decision-ledger.csv) contient 28 références de comparaison
adverse, dont 25 avec deux nombres de cartes connus. Les sources contiennent
32 actions volontaires d’enchère et 10 mises forcées, comptées séparément des
tirages. Les opportunités légales inconnues ne sont pas comptées comme vérifiées.
Le format Phenom étudié est documenté à partir du [dépôt PokeitCo/fpdb-chaz](https://github.com/PokeitCo/fpdb-chaz/tree/b26d859a0643281f64bc751b51f21138864df16a), dont les [échantillons et limites de redistribution](mixed-games-wave10-phenom-import.md) sont précisés. Les 118 chemins et 214 entrées historiques exacts n’ont pas été
retrouvés. L’inventaire courant ne les reconstitue pas.

## G. Mutations

25 mutations ciblées tuées, zéro survivante, équivalente ou bloquée. Des
contrôles ont été renforcés après la première campagne. Les tests responsables,
durées et empreintes figurent dans [le rapport](wave10-mutation-report.md)
et son JSON. Cette sélection ne couvre pas toutes les mutations possibles.

## H. Bases

SQLite, PostgreSQL 16.16 et MariaDB 13.1.2 ont donné des résultats normalisés
identiques sur les deux mains A-5. Les tests Phenom synthétiques ont aussi
vérifié import, doublons, reconstruction et navigation sur ces backends.
MySQL Oracle reste non vérifié. Voir [la parité](wave10-database-parity.md).

## I. Performances

Sur 20 mains et dix répétitions, l’import médian passe de 143,889 à
144,204 ms, Research à chaud de 11,502 à 12,463 ms. Les requêtes SQL
comptées restent stables. Les médianes, p95, autres mesures et limites sont
dans [le rapport de performance](wave10-performance-report.md). Le corpus
reste trop petit pour une conclusion de production.

## J. Interface

Les fenêtres Research ont été testées en anglais et français, avec les thèmes
clair et sombre et des tailles compactes. Les captures avant/après restent
privées. Le contrôle ciblé a corrigé une troncature. L’audit global reste
en échec, avec 1 227 nouveaux constats dans son référentiel. Le HUD en direct
et les écrans physiques restent à vérifier. Voir [la QA visuelle](wave10-visual-qa.md).

## K. Reviews et merges

Le [tableau des reviews](wave10-pr-review-matrix.md) conserve les HEAD, bases,
checks et décisions. Les checks d’un ancien SHA ne valident pas un nouveau
HEAD. Les dépendances empilées doivent être fusionnées et reciblées avant
validation finale. Voir [le rapport de fusion](wave10-merge-report.md).

## L. Isolation PT4

Les 27 chemins protégés ont été comparés au diff cumulatif. Aucun n’a été
modifié par la campagne. La PR PT4 #1553 a évolué pendant les travaux puis a été fusionnée indépendamment dans development à `186226e83`. Les changements protégés hérités de cette fusion sont distingués des changements de la campagne dans le manifeste. La campagne n’a effectué aucune écriture sur cette branche. Des références locales concurrentes ont évolué, détaillées dans le manifeste. Aucun audit privé, script de comparaison ou service PT4 n’a été
utilisé. Voir [le contrôle d’isolation](wave10-pt4-isolation.md).

## M. Suite nécessaire

Terminer les checks applicables sur les SHA courants, traiter les alertes
restantes, puis fusionner les PR admissibles dans l’ordre des dépendances.
Obtenir des exports Phenom autorisés et des règles cash datées avant toute
activation. Étendre l’audit visuel, vérifier MySQL Oracle et les parcours
Replayer/HUD restants. Refaire les mesures sur un corpus représentatif avant
une certification de production.

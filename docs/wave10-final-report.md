# Mixed Games Wave 10 — rapport de campagne

## A. Synthèse

Verdict partiel. Les contrats génériques et les preuves ciblées sont intégrés.
La certification de production reste ouverte. Dix agents ont été lancés en
vagues, avec trois enfants et l’orchestrateur au maximum. La référence initiale
de development est `468d6683b1bcf8c81cd861b2ee5cef947df723b9`.
Le [manifeste](wave10-execution-manifest.json) indique la référence cumulative,
la révision de development et les contrôles. Neuf PR ont été créées et deux PR
existantes corrigées. Les onze sont fusionnées. L’orchestrateur en a fusionné
neuf. Les fusions de #1560 et #1569 ont été observées sur development.
Le [rapport de fusion](wave10-merge-report.md) détaille les décisions.
Aucune issue globale n’est clôturée sur la seule base de ces travaux.

#1560 avait ses checks applicables au vert et ses 345 tests ciblés passent
après fusion. #1569 a été fusionnée avec Codacy encore ACTION_REQUIRED et une
provenance native indépendante non vérifiée. Le parseur reste limité au format
2-7 FL USD documenté. Aucun profil de règles de mise en production n’est activé.
Les 188 tests ciblés de #1569 passent après fusion, avec deux ignorés.
L’orchestrateur n’a pas pris la décision de fusion de #1569.

La suite complète hors PT4, Qt, performance et manuel a réussi 21 278 tests sur
`96efdec0a75ccb31379fae596e3af64ee33be8e2`, avec 112 ignorés, deux échecs
attendus et 1 333 désélectionnés. Les changements amont ultérieurs sont couverts
par des contrôles ciblés. Sur development `64c666146837e1fddf240f507d067e002f55fbd9`,
165 tests ciblés passent et les 25 mutations sont tuées. La suite complète
n’a pas été répétée sur cette dernière révision. Les suites se recouvrent.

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

L’[inventaire](wave10-native-corpus.csv) recense 147 fichiers candidats.
Il contient 143 entrées à preuve insuffisante, deux doublons et deux mains
natives partiellement vérifiées. Ces deux mains représentent dix joueurs
distribués, 14 événements de tirage et 20 décisions de mise post-tirage.
Le [registre](wave10-decision-ledger.csv) contient 28 références de comparaison
adverse, dont 25 avec deux nombres de cartes connus. Les sources contiennent
32 actions volontaires d’enchère et 10 mises forcées, comptées séparément des
tirages. Les opportunités légales inconnues ne sont pas comptées comme vérifiées.
Le format Phenom étudié est documenté à partir du [dépôt PokeitCo/fpdb-chaz](https://github.com/PokeitCo/fpdb-chaz/tree/b26d859a0643281f64bc751b51f21138864df16a), dont les [échantillons et limites de redistribution](mixed-games-wave10-phenom-import.md) sont précisés. Les sources précises sont le [cash 2-7](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt), le [tournoi A-5](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/tour/Phenom/Draw/A5-3-Draw-6max-MTT-202605.txt) et la [projection statistique épinglée](https://github.com/PokeitCo/fpdb-chaz/blob/79780ff2ebebc0ab2c1aa30c31f74c0b82e311ca/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt). La licence et les droits de redistribution n’ont pas été établis. Les textes bruts ne sont pas redistribués. Les 118 chemins et 214 entrées historiques exacts n’ont pas été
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

Les 46 chemins protégés recensés ne sont pas modifiés par le diff de campagne
contre development. Trente et un chemins protégés sont hérités de development,
notamment des fusions indépendantes #1553 et #1635. Le statut de l’espace
utilisateur initial est inchangé. Six références de worktrees préexistants ont
évolué pendant la campagne. Un fetch générique a également avancé une référence
de suivi locale PT4. Ces écarts sont détaillés dans le manifeste et
[le contrôle d’isolation](wave10-pt4-isolation.md). Aucun audit privé, script de
comparaison ou service PT4 n’a été utilisé.

## M. Suite nécessaire

- Priorité haute avant activation de règles de production. Obtenir des exports
  Phenom autorisés et des règles cash datées couvrant cap et réouverture.
  La provenance et les droits des exemples publics PokeitCo restent à établir.
- Priorité haute pour la certification L5. Obtenir des historiques natifs
  supplémentaires et vérifier les droits et opportunités de mise.
- Priorité moyenne après disponibilité des historiques. Vérifier les animations
  et positions du Replayer, le HUD en direct, les écrans physiques et MySQL Oracle.
- Priorité moyenne avant certification de production. Résorber les constats de
  l’audit visuel global et mesurer les performances sur un corpus représentatif.
- Garder les issues ouvertes tant que leurs critères complets restent incomplets.

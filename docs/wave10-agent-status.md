# Résultats des dix missions Wave 10

Dix agents enfants ont été lancés en vagues. Trois enfants et l’orchestrateur
ont travaillé simultanément au maximum. Les résultats restent soumis aux
conditions de fusion du [tableau des reviews](wave10-pr-review-matrix.md).

| Agent | Mission | Résultat et vérification | Limite |
|---|---|---|---|
| pr1560 | Preuves de tirage | [#1560](https://github.com/jejellyroll-fr/fpdb-3/pull/1560), 345 tests après fusion | Fusion observée hors orchestrateur |
| pr1561 | Droits de mise et QA Phenom | [#1561](https://github.com/jejellyroll-fr/fpdb-3/pull/1561), 60 tests de droits | Règles cash incomplètes |
| rules | Sources officielles | [#1567](https://github.com/jejellyroll-fr/fpdb-3/pull/1567), matrice des règles et des dates | Plafonds et réouverture non démontrés pour certains périmètres |
| a5profile | Profil A-5 | [#1572](https://github.com/jejellyroll-fr/fpdb-3/pull/1572), 52 tests ciblés avec le moteur | Candidat Phenom inactif |
| fixedlimit | Moteur Fixed Limit | [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570), 94 tests ciblés | Politiques non documentées maintenues inconnues |
| native_review | Oracle natif et revue du parseur | [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571), 25 tests natifs et replay après correction des fins de ligne Windows | Animation des tirages et positions du replay non certifiées |
| phenom | Importeur Phenom | [#1569](https://github.com/jejellyroll-fr/fpdb-3/pull/1569), 188 tests réussis, deux ignorés, après correction des migrations et essais synthétiques sur bases jetables | Historique natif autorisé et formats complémentaires manquants |
| patorigin | Origine du PAT | [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568), 30 tests ciblés | Aucun adaptateur natif de cause vérifié |
| statcert | Certification statistique | [#1575](https://github.com/jejellyroll-fr/fpdb-3/pull/1575), 42 comparaisons natives, 165 tests ciblés après fusion et 25 mutations tuées | Aucun niveau L5, droits de mise natifs inconnus |
| nonregression | Bases, performance et interface | [#1573](https://github.com/jejellyroll-fr/fpdb-3/pull/1573), parité SQLite, PostgreSQL, MariaDB, tests Qt et garde CI des bases | Audit visuel global en échec, MySQL Oracle et HUD réel non vérifiés |

Les tests ciblés des agents se recouvrent. Les résultats cumulés sont indiqués
séparément dans le [rapport final](wave10-final-report.md).

# Rapport de fusion Wave 10

Les décisions portent sur les checks du HEAD exact. Les détails et les bases
sont dans le [tableau des reviews](wave10-pr-review-matrix.md) et le
[manifeste](wave10-execution-manifest.json).

## Fusions effectuées par l’orchestrateur

| PR | SHA intégré | Vérification locale après fusion |
|---|---|---|
| [#1567](https://github.com/jejellyroll-fr/fpdb-3/pull/1567) | `b6020fe8bbfa41374e5d94a6386b8fe8d27776b0` | Liens de documentation valides |
| [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568) | `562441914280c0db88ce4713af32ebc53e8c74b5` | 30 tests du contrat PAT |
| [#1561](https://github.com/jejellyroll-fr/fpdb-3/pull/1561) | `11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3` | 60 tests de règles et droits |
| [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570) | `07e4ad6e20a4b96e81e77bdc1a9afa890acb64fd` | 94 tests Fixed Limit |
| [#1572](https://github.com/jejellyroll-fr/fpdb-3/pull/1572) | `1f5a36d2d9f6e68afc326380f3bed30b8d03f1ea` | 105 tests de règles |
| [#1573](https://github.com/jejellyroll-fr/fpdb-3/pull/1573) | `6886a5a7e84bbc631d639656b8566dc6c6e55daa` | Tests SQL, Qt et performance ciblés réussis |
| [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) | `19262744af7082a3265d421d4b6e193d94a7e688` | 25 tests et replay Qt réussis |
| [#1575](https://github.com/jejellyroll-fr/fpdb-3/pull/1575) | `64c666146837e1fddf240f507d067e002f55fbd9` | 165 tests ciblés et 25 mutations réussis |
| [#1624](https://github.com/jejellyroll-fr/fpdb-3/pull/1624) | `81d621243cce1d73fa20b840c0b578907c4925a3` | YAML intégré identique au blob revu, chargement réussi |

#1624 corrige le budget du job Linux après trois timeouts Qt à 40 minutes.
Le pas Qt dispose de 70 minutes, le job Linux de 150 minutes et les autres
systèmes de 100 minutes. La revue Qodo du plafond global a été traitée.
Actionlint et tous les checks applicables ont réussi avant fusion.
Les tests, la couverture et les délais par test restent inchangés.

## Fusions observées pendant l’attente

[#1560](https://github.com/jejellyroll-fr/fpdb-3/pull/1560) a été observée
fusionnée à `bc5b11fb7878578a0f5f3cadc393b70efde4402b`. Le HEAD
`30a09489ad8f6e03e84163ae445fd760a3d0be20` avait 13 checks réussis
et quatre ignorés pour les tâches de publication. Le job macOS a réussi après
une reprise ciblée. Les 345 tests ciblés ont aussi réussi sur le SHA intégré.

[#1569](https://github.com/jejellyroll-fr/fpdb-3/pull/1569) a été observée
fusionnée à `f383391a846e311ad5fddf16a2ba8eaf58cfba93` sans fusion
par l’orchestrateur. Codacy restait ACTION_REQUIRED avec six avertissements de
nommage sur les conventions historiques. Les conditions de provenance et de
redistribution du [format public PokeitCo](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt)
restent non vérifiées. Le parseur enregistré couvre la forme 2-7 FL USD
documentée. Les 188 tests ciblés passent sur le SHA intégré, avec deux ignorés.
#1558 reste ouverte. Aucun profil de règles de mise en production n’est activé.

## Validation de la dernière intégration

#1573 a été vérifiée sur l’arbre de fusion courant. Après fusion, 82 tests
ciblés passent avec deux ignorés et 13 tests Qt passent. #1571 a corrigé les
empreintes des fins de ligne Windows et a été vérifiée sur l’arbre de fusion.
#1575 utilise une lecture Git en lecture seule et des processus de mutation
isolés. Les 42 comparaisons statistiques et 25 mutations ont été vérifiées sur
l’arbre de fusion. Les checks du HEAD `96efdec0a75ccb31379fae596e3af64ee33be8e2`
ont réussi après une reprise ciblée du job macOS sans runner. La revue
indépendante a validé le périmètre intégré.

La suite complète de 21 278 tests a réussi sur ce HEAD. Après intégration de
#1575 et des changements amont, 165 tests ciblés et 25 mutations ont réussi sur
`64c666146837e1fddf240f507d067e002f55fbd9`. Les suites se recouvrent.
Les états des workflows post-fusion sont relevés dans le manifeste. GitHub a
annulé plusieurs exécutions anciennes lors de nouvelles mises à jour de
development. Aucun workflow PT4 n’a été lancé ou annulé par la campagne.

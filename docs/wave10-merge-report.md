# Rapport de fusion Wave 10

[#1567](https://github.com/jejellyroll-fr/fpdb-3/pull/1567) a été fusionnée
par squash à `b6020fe8bbfa41374e5d94a6386b8fe8d27776b0`. Tous ses checks
applicables ont réussi sur `49193f26b`, sans fil ouvert. Le contrôle des liens
sur le SHA intégré a réussi avec 150 documents. La CI post-fusion [a été remplacée](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/51598600794) par une exécution sur un SHA ultérieur.
[#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568) a été fusionnée
par squash à `562441914280c0db88ce4713af32ebc53e8c74b5` après réussite des
checks applicables sur `f689f5f43`. Le contrat générique est autonome sur
development. Les 30 tests du contrat ont réussi après fusion. La [CI de ce SHA](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/51599595358) a été remplacée après la fusion indépendante de #1574 à `940cb18d54b4133bae98696f4597a1fc77dd613d`. La [CI de development](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/51610602266) reste suivie.
[#1561](https://github.com/jejellyroll-fr/fpdb-3/pull/1561) a été fusionnée par squash à `11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3`. Tous les checks applicables ont réussi sur `7b154b807`, dont macOS après une relance ciblée. Les 60 tests de droits et règles ont réussi sur le SHA intégré. [La CI post-fusion](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/51612744348) et [CodeQL](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/51612743469) sont suivis.

[#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570) a été fusionnée par squash à `07e4ad6e20a4b96e81e77bdc1a9afa890acb64fd`. Tous les checks applicables ont réussi sur `b944293e4`, après une reprise ciblée de macOS. Les 94 tests du moteur passent sur le SHA intégré. Le cumul actualisé réussit 413 tests ciblés et tue les 25 mutants sélectionnés.

#1560 a été réconciliée avec ce moteur à `af2c871761d7cc37dbd9f1b1be402ffaf4d4e0a3`. Les 334 tests de sa base réconciliée, Ruff et mypy ont réussi. Une revue indépendante confirme la conservation des observations de tirage et des faits pré-action. Le HEAD a ensuite avancé à `be596e42e4980fb88224a1c5a70fe14b7857abed` pour normaliser les décimales du ledger entre bases SQL. La revue indépendante et les 240 tests du merge sur development `0f7b4b94a` ont réussi. #1572 a été reciblée sur development à `9cdb7c5f779a2412f9c37aba5a5b76bf5341923e`.  Sa revue indépendante et 108 tests réussissent. Les nouveaux checks doivent réussir sur chacun de ces HEAD avant fusion.

[#1572](https://github.com/jejellyroll-fr/fpdb-3/pull/1572) a été fusionnée à `1f5a36d2d9f6e68afc326380f3bed30b8d03f1ea` après réussite des checks applicables. Les 105 tests ciblés passent après fusion.

La CI Linux de #1560 a atteint trois fois la limite Qt de 40 minutes, à 90 %, 75 % et 86 %. [#1624](https://github.com/jejellyroll-fr/fpdb-3/pull/1624) propose de porter uniquement cette limite à 70 minutes. Les tests, la couverture et les contrôles restent inchangés. Cette PR porte aussi le plafond du job Linux à 150 minutes et conserve 100 minutes ailleurs. Une observation Qodo sur le plafond global a été corrigée. La revue indépendante et actionlint passent sur `652f1ece52a29340d8ec4f825e9133e83646bf70`. Tous les checks applicables ont réussi, puis #1624 a été fusionnée à `81d621243cce1d73fa20b840c0b578907c4925a3`. Le YAML intégré correspond au blob revu et se charge correctement.

Les décisions et SHA exacts figurent dans le [tableau des reviews](wave10-pr-review-matrix.md).
Les checks applicables doivent réussir sur le HEAD courant. Une annulation,
une erreur, un état en attente ou un résultat neutre inexpliqué bloque la fusion.

Les dépendances empilées sont #1570 sur #1561, #1572 sur #1570, et #1568,
#1571, #1573 et #1575 sur #1560. #1568 fournit un contrat générique autonome validé
sur development. Après fusion d’une dépendance, recibler la PR sur
development, vérifier le diff et attendre les nouveaux checks. #1567 et
#1569 visent directement development.

#1575 est ouverte pour revue sur #1560. Ses validations complètes dépendent de
#1568, #1570 et #1571. #1569 reste bloquée pour une activation de production
faute de preuve indépendante de provenance et de permission de redistribution du [format public PokeitCo](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt). Le parseur reste limité à cette forme observée.

Avant chaque fusion, actualiser development, contrôler les chemins protégés,
les reviews, les checks et le SHA attendu. Après fusion, enregistrer le SHA
de fusion, vérifier les modifications intégrées et les tests critiques,
puis surveiller la CI post-fusion. Aucun auto-merge ni contournement de
protection n’est utilisé.

## Reprises des contrôles

La CI précédente de #1560 a dépassé la limite de 40 minutes sur la suite Qt Linux. Le passage sans interface avait réussi 20 749 tests. Les tests ciblés reproduisent aussi le correctif de préfixe et les preuves natives manquantes. La CI du HEAD courant doit réussir avant fusion. Une exécution ancienne de macOS a été annulée faute de runner et seul ce job a été relancé pour #1561.

La revue Qodo de #1575 a conduit à une réconciliation décisionnelle et à une validation du test non muté avant chaque mutation. Les 25 mutants ciblés sont tués sur le cumul. Codacy signale encore des appels subprocess dans les outils de génération. Les exécutables sont validés, les arguments sont fixes et le shell est désactivé. Les sept alertes statiques concernent l’import et les appels subprocess. Elles restent bloquantes tant que le check Codacy échoue. La PR est ouverte pour revue et reste sans GO de fusion.

Des exécutions CI propres aux PR #1560 et #1569, restées en file après remplacement, ont été annulées pour libérer les ressources. Aucun workflow PT4 n’a été lancé ou annulé.

#1560 est à `6f808d5524de58f1d8e9a3d57bd84e36e33a1594` après intégration de development `bcb170c0d14893ad6455eadb0a3565e692cc854b`. Ce dernier apporte une fusion indépendante Winamax. L’arbre du HEAD correspond exactement au merge calculé depuis `9326936dd` et development. Cette révision précédente anonymisait uniquement une fixture temporaire d’oracle. La revue indépendante confirme que la source et les cartes restent inchangées. Les 240 tests passent sur la base réelle de #1560. Les bases réelles de #1571, #1573 et #1575 ont été revérifiées.

Sur #1569, la fabrique de configuration partagée remplace un import de fixture signalé inutilisé par Codacy. Les noms des méthodes de conversion suivent l’interface historique. Les résultats des checks du nouveau HEAD restent à obtenir.

## Contrôles de sécurité complémentaires

La revue indépendante de `33bbfd528` sur #1569 a confirmé la conservation des fixtures isolées. Les anciennes alertes de nommage concernent le module enregistré et les hooks de l’interface historique.

Sur #1570, le check CodeQL `159543227908` est NEUTRAL car la comparaison de la configuration par défaut `/language:actions` manque. Les analyses explicites Python et Actions disposent de checks distincts. Les analyses explicites Python et Actions ont ensuite réussi. Le check CodeQL affiche désormais aucune nouvelle alerte. Cette neutralité antérieure ne valait pas validation des analyses explicites.

Le HEAD `e72cb1a43` de #1569 corrige une erreur mypy détectée par la CI sur les contraintes de cartes. La revue indépendante confirme le type des valeurs. Le mypy isolé et 48 tests ciblés passent. Le nouveau HEAD attend sa CI.

Pour #1570, la seule tâche restante de la première tentative était macOS en file depuis plus de deux heures. La tentative a été annulée puis ce seul job relancé. Les autres checks applicables réussis sont conservés par GitHub. Les tâches de publication et de badge sont réservées aux tags ou à development.

Après l’évolution de development, les 94 tests de #1570 passent sur son arbre de fusion avec `bcb170c0d`. Les checks de son HEAD restent ceux de `b944293e4`. Le job macOS relancé demeure en file.

## Échecs CI analysés et reprises ciblées

Sur `6f808d552`, le passage Linux hors interface a réussi 20 836 tests. L’étape Qt a atteint sa limite existante de 40 minutes à 95 %. Après annulation de cette exécution propre à #1560, seuls les jobs Linux en échec et macOS en file ont été relancés. Les autres résultats applicables sont conservés par GitHub.

Sur `b944293e4`, le job macOS de #1570 a compté 9 battements Qt pour un minimum de 15 dans un test FastHUD. Dix répétitions locales ciblées ont réussi. Cette observation suggère une sensibilité au temps d’exécution, sans établir sa cause exacte. Seul le job macOS a été relancé. Aucun seuil ni test n’a été modifié.

## Reprise après correction du budget CI

#1560 est désormais à `30a09489ad8f6e03e84163ae445fd760a3d0be20` après fusion non forcée de development `81d621243`. Les 345 tests ciblés passent. Le diff contient 20 fichiers, sans chemin PT4 ni workflow. La revue indépendante confirme que le code fonctionnel reste identique à `be596e42`. La CI de ce nouveau HEAD reste requise.

## Évolution partagée Winamax

La fusion indépendante #1602 a modifié `Hand.py` sur development `869b45b11`. La fusion cumulative conserve l’opt-in des blindes réellement postées et la correction des primes de replay. Les 107 tests ciblés Winamax, A-5, replay et Fixed Limit passent ensemble. Le merge-tree actuel de #1560 passe 240 tests. Le job macOS de #1560, annulé avant ses étapes, a été relancé seul et reste en file.

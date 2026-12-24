# Wave 10 — certification statistique de #1500

## Périmètre et méthode

Base de cette PR `cf9428df4512e3860cba08c2899e3c8b802a8355`. Le cumul local `4831cef9f49b1bf97b93922d878f25cce666d237` a servi à la certification complémentaire. Les résultats attendus viennent de populations synthétiques comptées à la main et de deux séquences natives annotées indépendamment. Les fonctions de production servent uniquement à mesurer les résultats obtenus.

Les variantes synthétiques sont `a5_3draw` et `27_3draw`, avec la règle de test `synthetic-wave10-v1`. Les deux mains natives sont des parties cash fixed-limit A-5 Triple Draw, KingsClub et Merge. Leur profil de droits de mise reste UNKNOWN. Ces échantillons historiques ne démontrent pas les règles actuelles des rooms.

Le [registre décisionnel](wave10-decision-ledger.csv) contient 20 décisions post-tirage, dont 12 KingsClub et 8 Merge. Les empreintes identifient les sources du dépôt. Les identifiants DB ne sont pas attribués dans ce registre de sources. Les tests d’import de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) vérifient séparément les clés DB et la reconstruction après intégration. Les références de source permettent de retrouver les actions, mais la navigation graphique Replayer n’a pas été vérifiée ici.

Le [diff statistique](wave10-statistical-diff.csv) compare 42 lignes, soit 7 statistiques × 3 rounds × 2 mains. Les compteurs attendus sont constants et ont été établis à partir des séquences natives. Les compteurs réels viennent de Research. La somme des numérateurs et des dénominateurs précède toute division.

## Contrats et résultats

Chaque dénominateur compte des décisions du joueur. Les comparaisons par adversaire de la matrice restent distinctes du nombre de décisions. Les résultats synthétiques ci-dessous donnent le numérateur et le dénominateur attendus et obtenus pour chaque variante.

| Statistique | Événement au numérateur | Population du dénominateur | Attendu et obtenu | Niveau synthétique |
|---|---|---|---|---|
| Bet Draw Advantage | Mise | Ouverture légale avec moins de cartes que l’adversaire | 2/4 | L2 |
| Bet Draw Disadvantage | Mise | Ouverture légale avec plus de cartes | 1/2 | L2 |
| Bet Equal Draw | Mise | Ouverture légale avec égalité exacte | 1/2 | L2 |
| Bet Pat vs Draw | Mise | Ouverture légale avec PAT explicite contre tirage positif | 1/2 | L2 |
| Fold vs Pat | Fold observé | Fold, call ou raise observé face à une mise d’ouverture PAT connue du même round | 40/100 | L2 |
| Raise Pat vs Draw | Raise légal | PAT explicite face à une mise d’ouverture d’un adversaire ayant tiré, avec droit de relance prouvé | 1/3 | L2 |
| Check-Raise Draw Disadvantage | Check-raise légal | Check préalable avec davantage de cartes tirées, puis mise d’ouverture adverse et droit de relance prouvé | 1/3 | L2 |

Pour les quatre premières statistiques, les checks légaux restent au dénominateur. Les comptages D3 contre D4 utilisent les nombres exacts. La présentation D3+ ne change pas la comparaison. Les actions face à un pari, les adversaires multiples et les droits explicitement fermés sortent de la population de ces métriques heads-up. Pour les deux statistiques de relance, une action observée ne prouve pas le droit de relancer. Pour Fold vs Pat, une relance observée avec droit inconnu reste une réponse non-fold. Une relance explicitement impossible est contradictoire et reste UNKNOWN.

Une donnée absente, invalide ou ambiguë et un droit nécessaire non établi restent UNKNOWN. Une situation connue hors contrat est exclue avec son motif, généralement UNSUPPORTED ou out_of_scope selon la sortie. N/A désigne ici une situation hors population. Aucun taux n’est calculé sans dénominateur. Le seuil minimal par défaut est 1, avec `below_sample` lorsque le seuil configuré dépasse le nombre d’opportunités. Un résultat de 1/1 ne mesure pas la stabilité statistique.

## Certification native par room

| Statistique | KingsClub, A-5 cash, règle UNKNOWN | Merge, A-5 cash, règle UNKNOWN |
|---|---|---|
| Bet Draw Advantage | L2, ouvertures UNKNOWN | L2, ouvertures UNKNOWN |
| Bet Draw Disadvantage | L2, ouvertures UNKNOWN | L2, ouvertures UNKNOWN |
| Bet Equal Draw | L2, ouvertures UNKNOWN | L2, ouvertures UNKNOWN |
| Bet Pat vs Draw | L2, ouvertures UNKNOWN | L2, ouvertures UNKNOWN |
| Fold vs Pat | L3 sur le round 3, 1/1 | L2, aucun PAT explicite démontré dans ce fichier |
| Raise Pat vs Draw | L2, droits UNKNOWN | L2, droits ou tirage UNKNOWN |
| Check-Raise Draw Disadvantage | L2, droits UNKNOWN | L2, droits ou tirage UNKNOWN |

L3 porte uniquement sur la séquence KingsClub vérifiée, au round 3, où Hero mise après PAT et Player3 passe. Le zéro de discard Merge ne démontre pas un PAT explicite. Les tests [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) couvrent aussi l’import SQLite, le réimport, la reconstruction et Research pour ces sources. Ils ne démontrent pas un profil de règles natif. Aucun niveau L5 n’est attribué. Les conditions de production et la couverture de rooms restent à établir.

## Reproduction

Depuis la racine du dépôt, après synchronisation de l’environnement uv de test

~~~sh
uv sync --frozen --extra test --no-install-project
uv run --no-sync python -m pytest -q tests/test_wave10_statistical_contract.py
uv run --no-sync python -m pytest -q tests/test_wave10_native_a5.py  # après intégration de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571)
uv run --no-sync python -m tools.wave10_statistical_diff --output /tmp/wave10-statistical-diff.csv
~~~

Les tests contrôlent également les cas multiway, les adversaires inconnus, les droits contradictoires et l’invariance face aux informations futures. Les tests de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) vérifient les séquences natives et leur persistance après intégration. Le diff natif couvre seulement les deux mains indiquées.

## État de cette PR

Sur la base de [#1560](https://github.com/jejellyroll-fr/fpdb-3/pull/1560), les tests statistiques donnent 19 réussites et un test ignoré pour la politique de short all-in de [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570). Le diff natif de 42 lignes et l’inventaire sont reproductibles sur cette base. La campagne de mutations donne 11 essais tués et 14 bloqués. Le rapport de mutation détaille les dépendances. Les contrôles d’import et de reconstruction de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) et les contrats de [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568) restent à intégrer avant la validation cumulative. La PR reste en brouillon.

## Sources natives

- [KingsClub](https://github.com/jejellyroll-fr/fpdb-3/blob/cf9428df4512e3860cba08c2899e3c8b802a8355/regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt)
- [Merge](https://github.com/jejellyroll-fr/fpdb-3/blob/cf9428df4512e3860cba08c2899e3c8b802a8355/regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt)

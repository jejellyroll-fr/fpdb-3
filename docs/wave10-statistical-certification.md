# Wave 10 — certification statistique de #1500

## Périmètre et méthode

Le cumul intègre les dépendances #1560, #1568, #1570, #1571 et #1573. Les résultats attendus viennent de populations synthétiques comptées à la main et de deux séquences natives annotées indépendamment. Les fonctions de production servent uniquement à mesurer les résultats obtenus.

Les variantes synthétiques sont `a5_3draw` et `27_3draw`, avec la règle de test `synthetic-wave10-v1`. Les deux mains natives sont des parties cash fixed-limit A-5 Triple Draw, KingsClub et Merge. Leur profil de droits de mise reste UNKNOWN. Ces échantillons historiques ne démontrent pas les règles actuelles des rooms.

Le [registre décisionnel](wave10-decision-ledger.csv) contient 20 décisions post-tirage, dont 12 KingsClub et 8 Merge. Les empreintes identifient les sources du dépôt. Les identifiants DB ne sont pas attribués dans ce registre de sources. Les tests d’import de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) vérifient séparément les clés DB et la reconstruction après intégration. Les références de source permettent de retrouver les actions, mais la navigation graphique Replayer n’a pas été vérifiée ici.

Le [diff statistique](wave10-statistical-diff.csv) compare 42 lignes, soit 7 statistiques × 3 rounds × 2 mains. Les compteurs attendus sont agrégés depuis les annotations décisionnelles indépendantes du registre natif. Le générateur vérifie également chaque état, numérateur et dénominateur décisionnel et écrit les valeurs réelles avec l’option `--ledger-output`. Les compteurs réels viennent de Research. La somme des numérateurs et des dénominateurs précède toute division.

## Contrats et résultats

Chaque dénominateur compte des décisions du joueur. Les comparaisons par adversaire de la matrice restent distinctes du nombre de décisions. Les résultats synthétiques ci-dessous donnent le numérateur et le dénominateur attendus et obtenus pour chaque variante.

| Statistique | Événement au numérateur | Population du dénominateur | Attendu et obtenu | Preuve synthétique |
|---|---|---|---|---|
| Bet Draw Advantage | Mise | Ouverture légale avec moins de cartes que l’adversaire | 2/4 | Test synthétique |
| Bet Draw Disadvantage | Mise | Ouverture légale avec plus de cartes | 1/2 | Test synthétique |
| Bet Equal Draw | Mise | Ouverture légale avec égalité exacte | 1/2 | Test synthétique |
| Bet Pat vs Draw | Mise | Ouverture légale avec PAT explicite contre tirage positif | 1/2 | Test synthétique |
| Fold vs Pat | Fold observé | Fold, call ou raise observé face à une mise d’ouverture PAT connue du même round | 40/100 | Test synthétique |
| Raise Pat vs Draw | Raise légal | PAT explicite face à une mise d’ouverture d’un adversaire ayant tiré, avec droit de relance prouvé | 1/3 | Test synthétique |
| Check-Raise Draw Disadvantage | Check-raise légal | Check préalable avec davantage de cartes tirées, puis mise d’ouverture adverse et droit de relance prouvé | 1/3 | Test synthétique |

Pour les quatre premières statistiques, les checks légaux restent au dénominateur. Les comptages D3 contre D4 utilisent les nombres exacts. La présentation D3+ ne change pas la comparaison. Les actions face à un pari, les adversaires multiples et les droits explicitement fermés sortent de la population de ces métriques heads-up. Pour les deux statistiques de relance, une action observée ne prouve pas le droit de relancer. Pour Fold vs Pat, une relance observée avec droit inconnu reste une réponse non-fold. Une relance explicitement impossible est contradictoire et reste UNKNOWN.

Une donnée absente, invalide ou ambiguë et un droit nécessaire non établi restent UNKNOWN. Une situation connue hors contrat est exclue avec son motif, généralement UNSUPPORTED ou out_of_scope selon la sortie. N/A désigne ici une situation hors population. Aucun taux n’est calculé sans dénominateur. Le seuil minimal par défaut est 1, avec `below_sample` lorsque le seuil configuré dépasse le nombre d’opportunités. Un résultat de 1/1 ne mesure pas la stabilité statistique.

## Observations natives par room

| Statistique | KingsClub, A-5 cash, règle UNKNOWN | Merge, A-5 cash, règle UNKNOWN |
|---|---|---|
| Bet Draw Advantage | Test synthétique, ouvertures UNKNOWN | Test synthétique, ouvertures UNKNOWN |
| Bet Draw Disadvantage | Test synthétique, ouvertures UNKNOWN | Test synthétique, ouvertures UNKNOWN |
| Bet Equal Draw | Test synthétique, ouvertures UNKNOWN | Test synthétique, ouvertures UNKNOWN |
| Bet Pat vs Draw | Test synthétique, ouvertures UNKNOWN | Test synthétique, ouvertures UNKNOWN |
| Fold vs Pat | Observation du round 3, 1/1 | Aucun PAT explicite démontré dans ce fichier |
| Raise Pat vs Draw | Test synthétique, droits UNKNOWN | Test synthétique, droits ou tirage UNKNOWN |
| Check-Raise Draw Disadvantage | Test synthétique, droits UNKNOWN | Test synthétique, droits ou tirage UNKNOWN |

L’observation porte uniquement sur la séquence KingsClub vérifiée, au round 3, où Hero mise après PAT et Player3 passe. Le zéro de discard Merge ne démontre pas un PAT explicite. Les tests de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) vérifient l’import SQLite, le réimport, la reconstruction et Research pour ces sources. Ils ne démontrent pas un profil de règles natif. Aucun niveau L5 n’est attribué. Les conditions de production et la couverture de rooms restent à établir.

## Reproduction

Depuis la racine du dépôt, après synchronisation de l’environnement uv de test

~~~sh
uv sync --frozen --extra test --no-install-project
uv run --no-sync python -m pytest -q tests/test_wave10_statistical_contract.py
uv run --no-sync python -m pytest -q tests/test_wave10_native_a5.py  # après intégration de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571)
uv run --no-sync python -m tools.wave10_statistical_diff --output /tmp/wave10-statistical-diff.csv
~~~

Pour reproduire l’inventaire, depuis la racine du dépôt, relever le SHA avec
`git rev-parse --verify HEAD`, puis remplacer `FULL_SHA` ci-dessous par ce SHA
complet. Exécuter la redirection dans un shell POSIX ou dans `cmd.exe` sous
Windows pour préserver les octets NUL. Avec PowerShell, utiliser `cmd.exe /c`
pour cette commande si la version ne préserve pas les octets natifs.

~~~sh
git ls-files -z -- regression-test-files tests/fixtures/hands > tracked-files.nul
uv run --no-sync python tools/wave10_corpus_inventory.py --manifest tracked-files.nul --source-sha FULL_SHA --output wave10-native-corpus.csv --metadata wave10-corpus-manifest.json
~~~

Le [fichier de métadonnées](wave10-corpus-manifest.json) conserve l’empreinte
SHA-256 du manifeste utilisé. Le SHA Git et le manifeste sont fournis par
l’appelant. L’outil vérifie le SHA contre HEAD dans un checkout Git standard, ainsi que
la portée des chemins et l’absence de doublons. Les dispositions Git non prises
en charge sont refusées. Il ne vérifie pas l’exhaustivité du manifeste ni
l’état de l’index ou des fichiers de travail. Comparer les CSV à l’inventaire publié et régénérer le manifeste
depuis le même checkout pour vérifier la reproduction.

Les empreintes SHA-256 des fichiers texte de l’inventaire sont calculées après
conversion des fins de ligne CRLF en LF. Les fichiers sources restent inchangés.
Cette convention rend les empreintes comparables entre les checkouts Windows et
Unix. Les doublons sont identifiés selon la même convention.

Les tests contrôlent également les cas multiway, les adversaires inconnus, les droits contradictoires et l’invariance face aux informations futures. Les tests de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) vérifient les séquences natives et leur persistance après intégration. Le diff natif couvre seulement les deux mains indiquées.

## Validation cumulative

Le [rapport de mutation](wave10-mutation-report.md) recense 25 mutants ciblés tués après réussite de chaque contrôle sans mutation. Le [JSON](wave10-mutation-results.json) conserve les durées, empreintes et tests responsables. Les résultats natifs ont été reproduits après intégration de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) et de [#1573](https://github.com/jejellyroll-fr/fpdb-3/pull/1573). La sélection ne constitue pas une couverture mutationnelle exhaustive.

## Sources natives

- [KingsClub](https://github.com/jejellyroll-fr/fpdb-3/blob/cf9428df4512e3860cba08c2899e3c8b802a8355/regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt)
- [Merge](https://github.com/jejellyroll-fr/fpdb-3/blob/cf9428df4512e3860cba08c2899e3c8b802a8355/regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt)

## Contrôle Full Tilt sans échange · #1557

La main `29885220000` se termine avant le premier tirage. Le fichier UTF-16
du dépôt a pour SHA-256 `00e6562bc7dd9c9c54fd199d0e8eaa446ec5ed108547785f25ce3a29e2ee0346`.
Le [test](../tests/test_fulltilt_a5_no_draw_1557.py) vérifie le parsing,
l’import, le doublon, la reconstruction après régénération du cache et l’absence de
décision de tirage dans Research et Replayer. Ce contrôle ne fournit aucun
échange pour D18. Une main indépendante atteignant le tirage reste à trouver.

## Dépendances et limites

Les contrats synthétiques atteignent L2. Les observations natives couvrent les
faits décisionnels des deux mains indiquées et le Fold vs Pat observé sur
KingsClub. Les droits de mise des rooms restent UNKNOWN. Aucune certification
L5 ni activation de profil de production n’est revendiquée.

Les règles fixed-limit et la réouverture relèvent de [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570). Les contrôles natifs et la reconstruction relèvent de [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571). L’origine du PAT relève de [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568). Les règles de room restent suivies dans [#1548](https://github.com/jejellyroll-fr/fpdb-3/issues/1548) et [#1549](https://github.com/jejellyroll-fr/fpdb-3/issues/1549).

L’exemple `313c5cee418a` est tiré du [fichier public PokeitCo/fpdb-chaz](https://github.com/PokeitCo/fpdb-chaz/blob/79780ff2ebebc0ab2c1aa30c31f74c0b82e311ca/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt). Les trois décisions Phenom référencées dans #1500 sont testées sous forme de projections synthétiques du résultat observé, 2/3. Une projection de 16c0fbb19c41 vérifie l’exclusion de Fold vs Pat lorsque le parieur réel a tiré. Les projections de 531689921580 et ebac37187c93 couvrent les situations multiway de relance et de check-raise. Le droit de relancer reste UNKNOWN. Ces projections ne certifient pas l’import natif Phenom. Le périmètre et les limites de l’import sont décrits dans [la documentation Phenom](mixed-games-wave10-phenom-import.md) et [#1558](https://github.com/jejellyroll-fr/fpdb-3/issues/1558).

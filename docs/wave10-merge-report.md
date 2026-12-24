# Rapport de fusion Wave 10

[#1567](https://github.com/jejellyroll-fr/fpdb-3/pull/1567) a été fusionnée
par squash à `b6020fe8bbfa41374e5d94a6386b8fe8d27776b0`. Tous ses checks
applicables ont réussi sur `49193f26b`, sans fil ouvert. Le contrôle des liens
sur le SHA intégré a réussi avec 150 documents. La CI post-fusion est suivie
sur [ce run](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/51598600794).
[#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568) a été fusionnée
par squash à `562441914280c0db88ce4713af32ebc53e8c74b5` après réussite des
checks applicables sur `f689f5f43`. Le contrat générique est autonome sur
development. Le run de #1567 peut être remplacé par la CI de ce nouveau SHA
de development, selon la concurrence configurée dans le dépôt.
Les décisions et SHA exacts figurent dans le [tableau des reviews](wave10-pr-review-matrix.md).
Les checks applicables doivent réussir sur le HEAD courant. Une annulation,
une erreur, un état en attente ou un résultat neutre inexpliqué bloque la fusion.

Les dépendances empilées sont #1570 sur #1561, #1572 sur #1570, et #1568,
#1571 et #1573 sur #1560. #1568 fournit un contrat générique autonome validé
sur development. Après fusion d’une dépendance, recibler la PR sur
development, vérifier le diff et attendre les nouveaux checks. #1567 et
#1569 visent directement development.

#1575 reste en brouillon sur #1560. Ses validations complètes dépendent de
#1568, #1570 et #1571. #1569 reste bloquée pour une activation de production
faute d’export natif autorisé et exploitable.

Avant chaque fusion, actualiser development, contrôler les chemins protégés,
les reviews, les checks et le SHA attendu. Après fusion, enregistrer le SHA
de fusion, vérifier les modifications intégrées et les tests critiques,
puis surveiller la CI post-fusion. Aucun auto-merge ni contournement de
protection n’est utilisé.

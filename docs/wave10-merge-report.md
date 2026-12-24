# Rapport de fusion Wave 10

Aucune fusion Wave 10 n’est enregistrée à ce relevé. Les décisions et SHA
exacts figurent dans le [tableau des reviews](wave10-pr-review-matrix.md).
Les checks applicables doivent réussir sur le HEAD courant. Une annulation,
une erreur, un état en attente ou un résultat neutre inexpliqué bloque la fusion.

Les dépendances empilées sont #1570 sur #1561, #1572 sur #1570, et #1568,
#1571 et #1573 sur #1560. Après fusion d’une dépendance, recibler la PR sur
development, vérifier le diff et attendre les nouveaux checks. #1567 et
#1569 visent directement development.

Avant chaque fusion, actualiser development, contrôler les chemins protégés,
les reviews, les checks et le SHA attendu. Après fusion, enregistrer le SHA
de fusion, vérifier les modifications intégrées et les tests critiques,
puis surveiller la CI post-fusion. Aucun auto-merge ni contournement de
protection n’est utilisé.

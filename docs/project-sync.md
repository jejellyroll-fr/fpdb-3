# Réconciliation du projet personnel FPDB-3

Le projet autorisé est le [projet 2](https://github.com/users/jejellyroll-fr/projects/2).
La vue 8 filtre sur les issues. Une PR liée, une carte PR et une livraison
effective sont trois observations distinctes. Le moteur ne crée aucune carte
PR et ne modifie ni les vues, ni les liens natifs, ni les issues.

## Utilisation

Python 3.11 ou ultérieur et `gh` authentifié sont nécessaires. La lecture
du projet personnel exige un accès Projects. L’application exige le scope
`project` pour un jeton classique, ainsi que la lecture du dépôt. Le
`GITHUB_TOKEN` du dépôt ne donne pas accès au projet personnel.

```sh
python tools/project_sync.py --plan /chemin/prive/plan.json
python tools/project_sync.py --issues 1495 1497 1749 --plan /chemin/prive/lot.json
python tools/project_sync.py --issues 1495 1497 1749 --apply --journal /chemin/prive/journal.jsonl
python tools/project_sync.py --issues 1495 1497 1749 --confirm-closed --apply --journal /chemin/prive/journal.jsonl
python tools/project_sync.py --issues 42 --historical --plan /chemin/prive/historique.json
python tools/project_sync.py --issues 42 --historical --allow-add --apply --journal /chemin/prive/journal.jsonl
python tools/project_sync.py --apply --journal /chemin/prive/journal.jsonl --restore-item ITEM_ID --restore-field Phase
python -m pytest -o addopts= tests/test_project_sync.py tests/test_campaign_coordination.py tests/test_counter_sync.py
python tools/project_sync_mutations.py
ruff check tools/project_sync.py tools/project_sync_mutations.py tests/test_project_sync.py
```

Le plan contient les valeurs initiales et les identifiants. Le conserver hors
du dépôt. L’application reconstruit le plan depuis GitHub et relit chaque carte
avant et après écriture. Un conflit ou une lecture incomplète interrompt le lot.
Le journal conserve les intentions et les écritures vérifiées. Après une erreur,
relire GitHub avant de relancer. La restauration vérifie la valeur actuelle et
ne supprime jamais de carte. GitHub ne fournit pas de comparaison atomique lors
de la mutation, une modification simultanée dans la fenêtre entre lecture et
écriture reste possible.

## Politique

Une correction explicitement autorisée de Phase sur une issue fermée comme
terminée peut être ciblée avec `--confirm-closed` et des numéros précis.
Les exceptions, blocages, réserves et catégories protégées restent protégés,
même avec cette option. Une exception sans autorisation explicite de modifier
la phase doit être examinée par son responsable.

Le fichier `tools/project_sync.json` fixe le dépôt, le projet, la branche,
les bornes historiques et le plafond d’écritures. Les éléments archivés et
les autres dépôts sont ignorés. Les absences antérieures à la borne restent
à examiner. L’ajout automatique exige un événement de création récent.
La collecte pagine explicitement les cartes actives et archivées afin de
préserver les retraits et archives lors du calcul des absences.
Une absence détectée après un événement manqué reste à vérifier afin de
préserver les retraits volontaires. Un ajout après examen exige des numéros explicites et
`--historical --allow-add` après vérification de leur retrait éventuel.
Les corrections de fermeture antérieures à la journée de référence exigent
`--historical` et des numéros explicites.

Seuls Phase, CI, Certification et Clôture candidate sont autorisés. Le statut
natif n’est jamais écrit. Le workflow natif Auto-close issue réagit à Done,
donc aucune écriture de Done n’est effectuée. Les fermetures comme terminées
sont relues avant de corriger Phase. Une fermeture ne prouve aucune recette.
Les parents et épiques restent sous contrôle humain. Les exceptions,
blocages, réserves et phases inconnues sont conservés.
Les identifiants de `protected_content_ids` désignent les épiques dont le
pilotage reste manuel, y compris avant la création de carte. Leur ajout ne
renseigne aucune phase. Toute modification de cette liste demande une
vérification de la décision de pilotage.

Les liens natifs des PR ouvertes établissent le travail actif. Une PR en
brouillon ou demandant des modifications prévaut sur une PR prête à revoir.
Pour les références complémentaires, `work` accepte par numéro d’issue
un objet contenant `scope`, `approved_by` et `prs`. Le périmètre doit
correspondre exactement au champ Périmètre suivi. Une PR fusionnée
partiellement maintient le travail en cours. Les mentions libres ne suffisent
jamais. Utiliser `Refs #N` pour les travaux partiels et réserver `Closes #N`
aux livraisons réellement éligibles. Les liens natifs restent gérés par GitHub.

Une entrée `deliveries` exige les mêmes éléments, un `sha` et les PR
de tout le périmètre. Chaque SHA de fusion doit être ancêtre du SHA suivi,
qui doit correspondre à la tête actuelle de development. Cette règle
conservatrice exige une nouvelle validation lorsque la branche avance.
`resolve_head: true` permet à une politique de périmètre approuvée de suivre
la tête courante. Les ancêtres et le contrôle métier sont alors vérifiés à
nouveau sur cette tête. `certification_check` doit désigner un couple nom et
application autorisé.
`certification_checks` contient les couples `name` et `app_id` des
contrôles métier explicitement approuvés. Une livraison peut préciser
`certification_check_id`. Le contrôle doit réussir sur le SHA suivi et
être le dernier de ce nom et de cette application. Une certification réussie
permet de proposer Clôture candidate uniquement si les contrôles CI requis
sont également verts. Une reprise du travail signale la candidature périmée
sans effacer une décision dont l’origine automatique est inconnue. Une
livraison contradictoire avec du travail partiel exige une revue. Une
certification ne ferme jamais l’issue.

`required_checks` contient les couples `name` et `app_id` des contrôles
CI applicables au périmètre suivi. En leur absence, CI reste inchangée.
Le plan conserve les identifiants et résultats du SHA intégré ainsi que
la branche, l’URL et la tentative lorsqu’elles sont disponibles. La CI de
tête de PR n’est pas assimilée à la CI intégrée. Une annulation reste
annulée. Une relance plus récente du même contrôle prévaut.
Les listes sont vides initialement pour éviter d’inventer une preuve.

## Actions et exploitation

Le workflow lit exclusivement le code courant de la branche par défaut.
Les événements de PR et de revue passent par un signal sans accès privilégié.
Le signal ne récupère aucun code. La réconciliation relit les données GitHub
avec le code de la branche par défaut, sans utiliser les artefacts du signal.
Les événements de PR et de CI ne fournissent aucun code ni artefact exécuté.
Les écritures sont sérialisées. GitHub peut remplacer une exécution en attente,
et les événements peuvent être retardés. La réconciliation à la minute 17
reprend l’état courant, généralement dans l’heure hors file d’attente ou panne.
Le plafond interrompt un lot trop grand avant toute écriture.

Configurer le secret de dépôt `PROJECT_SYNC_TOKEN` avec un accès Projects
personnel en écriture et la lecture du dépôt. Le scope classique documenté
par GitHub est `project` avec les droits de lecture nécessaires au dépôt.
Ne pas afficher sa valeur. Le secret doit être disponible pour les exécutions
sur la branche par défaut.

```sh
gh workflow run project-sync.yml --ref development -f apply=false
gh workflow run project-sync.yml --ref development -f apply=true -f 'issues=1495 1497 1749' -f historical=true
gh run list --workflow project-sync.yml
gh run view RUN_ID
```

Après vérification du premier lot, activer les événements et l’horaire avec
`gh variable set PROJECT_SYNC_ENABLED --body true`. Le lancement manuel
fonctionne indépendamment de cette variable. L’horaire est en UTC.
Pour désactiver, utiliser `gh variable set PROJECT_SYNC_ENABLED --body false`.
Un horaire configuré ne prouve pas qu’un passage planifié a réussi.
Le journal limité est conservé sept jours comme artefact du run.
Pour restaurer, télécharger ce journal dans un répertoire privé et utiliser
la commande ciblée ci-dessus. Une restauration ne doit jamais écrire Status.

Les règles natives du projet, notamment Auto-close issue, restent inchangées.
Les vues et les filtres sont consultables dans GitHub et ne sont pas modifiés.

## Simulation de référence du 29 décembre 2026

Le relevé initial a proposé trois corrections de Phase pour des issues déjà
fermées comme terminées. Aucune modification du statut natif, de CI ou de
certification n’a été proposée. Les absences historiques ont été isolées
pour vérification. Le plan complet et les identifiants restent privés.

| Carte fictive | Ancienne phase | Nouvelle phase | Motif |
|---|---|---|---|
| A | Backlog | Terminé | Fermeture comme terminée |
| B | Backlog | Terminé | Fermeture comme terminée |
| C | En cours | Terminé | Fermeture comme terminée |

Ce relevé est une simulation. Relancer le moteur pour obtenir les valeurs
actuelles avant toute application.

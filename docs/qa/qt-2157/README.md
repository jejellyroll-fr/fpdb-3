# Vérification du bureau Qt · #2155 à #2159

## Périmètre et provenance

La référence de l'audit était `42927c5e6f34e9fb83582f4dc46f956c49280ab9`.
La comparaison finale A/B/C utilise la base `4a06cb5ba78fd6c863d390e2982796085d74f97b`.
A est cette base, B ajoute #2155 (`3c65027b1780d91dae90019cf759ed4374df4e0a`),
C ajoute les correctifs et la proposition de premier démarrage
(`a5a262b0347f477d65d57d748234c85d63bbd013`).

La branche distante a ensuite avancé à
`32d36c9b1bf45aa60d6d025e16941c2954f44346`. Les changements entrants
concernent KingsClub, le replayer, les statistiques et les catalogues.
L'intégration locale sur cette base est `979e3167227c6e0f819e972651b8da0df4f8193a`.
La cible a ensuite avancé à `bcb705616997b3ec7bad477e665a3e702a00165c`
avec les campagnes Phenom et détection PokerStars. Les branches de revue
ci-dessous partent de ce SHA. L’intégration cumulative correspondante est
`366bacc5370409f26460b4a5fddf348bdf502213`.

La proposition de premier démarrage reste réservée au responsable de #2055.
Elle est incluse dans l'intégration expérimentale et exclue du correctif publié de #2158.

| Lot | Branche de revue | SHA de revue |
| --- | --- | --- |
| #2155 | `codex/desktop-timer-bcb-sszu2d` | `3c65027b1780d91dae90019cf759ed4374df4e0a` |
| #2156 et #2159 | `codex/desktop-version-bcb-sszu2d` | `8f1329c19f86471a3048622f08b434845add4a89` |
| #2158 | `codex/desktop-detector-bcb-sszu2d` | `15496857bb11b77cbf9ca6c25677828cb6dd43b2` |

## #2155 · Fonctionnement et mesure

Les huit cas déterministes donnent quatre échecs sur la référence et huit succès
après correction. Le retard terminal est enregistré une seule fois sans ajouter
de signal. Les deux ordres d'événements Qt sont exercés avec une attente de
250 ms. Les seuils de 100 ms et 1 000 ms restent inclusifs pour la sévérité.
Les 51 tests ciblés passent sur la branche de revue.
Les six mutations échouent sur des assertions comme indiqué dans
`bcb-deadline.txt`.

Les changements portent sur `ui_instrumentation.py`,
`tests/test_ui_instrumentation.py` et
`tools/verify_qt_deadline_mutations.py`. Le nombre de signaux est conservé
dans le rapport. Les exceptions arrêtent le moniteur.

## #2156 et #2159 · Rapport Version

Les 56 tests ciblés passent. Le rapport démarre après le premier rendu et
les sondes utilisent des valeurs simples issues de l'instantané du fil Qt.
Un résultat obsolète est ignoré et la copie attend la fin de la collecte.
Le délai de 20 secondes borne l'attente de l'interface. Un import Python déjà
engagé peut continuer dans un fil daemon après annulation.
Un échec de statut Git reste inconnu. Les données de provenance embarquées
restent disponibles hors ligne.

Les fichiers concernés sont `GuiVersionInfo.py`, `version_info.py` et leurs
tests ciblés. Le retrait des alias de police est un commit distinct.
Les mesures des phases figurent dans `version-phases.json`.
Sur Cocoa, le contrôle source a émis un avertissement pour
`-apple-system` avec un coût de 35 ms. Cet avertissement est absent du
contrôle candidat. Aucun filtre de journal n'a été ajouté.

## #2158 · Détection iPoker

Les douze scénarios synthétiques couvrent PMU Poker, Bwin.fr Poker et
ChampionPoker. `ipoker-baseline.json` et `ipoker-candidate.json` montrent
les six refus avec fuite d'alias et de chemin avant correction, puis les six
avertissements anonymisés. Un fichier quelconque ne confirme aucune main.
Les 146 tests ciblés passent. La sélection de premier démarrage proposée ajoute
deux tests Qt et garde la validation finale.

Les fichiers publiables sont `DetectInstalledSites.py`,
`ModernSitePreferences.py` et leurs tests. La projection dans
`first_run_setup.py` et `tests/qt/test_first_run_access_2158.py` reste une
proposition locale pour #2055, commit `bdda5abc55fbad6a53a7164ea883a1fe522a261f`
sur la branche `codex/first-run-access-proposal-2158-sszu2d`.
Les refus sont simulés. Aucune autorisation TCC réelle ni import de mains
réelles n'a été certifié.

## #2157 · Mesures

Les fichiers `new-*.json` conservent les échantillons bruts des trois états.
Les fichiers `cold-*.json` ajoutent trois processus distincts par état pour
Version. Les fichiers `new-A-cocoa.json` et `new-C-cocoa.json` utilisent
Cocoa sur macOS arm64, avec Python 3.12.14 et Qt 6.11.1.
Les autres mesures utilisent Qt hors écran sur la même machine, en mode
source, avec une fenêtre de 900 × 600 et une base SQLite synthétique vide.

Le moniteur indépendant démarre 200 ms avant le clic et continue au moins
300 ms après le résultat utile. Un second minuteur mesure la réponse à une
interaction synthétique. Le contrôle synchrone et le travail en arrière-plan
durent chacun 250 ms. La fin utile correspond au premier rendu et, pour
Version, à la disponibilité de la copie du rapport. Le sondage de disponibilité
se fait toutes les 10 ms. Cette mesure ne prouve pas la justesse des données SQL.

Pour Version à froid, les médianes de premier rendu A/B/C sont 1 308 /
1 274 / 127 ms. Les médianes jusqu’au résultat utile sont 1 315 / 1 279 /
1 224 ms. Le retard maximal du témoin indépendant a pour médianes 1 306 /
1 267 / 92 ms. Chaque série comprend trois processus.

`summary.csv` donne les effectifs, médianes et p95 par rang supérieur.
Le premier passage d'une route dans le processus peut bénéficier d'imports
effectués par d'autres routes. Les processus dédiés à Version distinguent le
premier affichage et la réouverture. Les séries restent courtes.
Les phases import, construction et insertion figurent dans chaque échantillon.

L'inventaire au SHA testé compte 22 appels à `open_tab`.
Avant le chronomètre, `tab_auto_import` modifie l'option d'automatisation,
`tab_bulk_import` lit les chemins par défaut et `tab_main_help` construit
son étiquette. Les autres méthodes recensées ne font pas de travail exécutable
avant l'appel, hors définition de fonctions locales.
Le véritable point d'entrée du replayer est `GuiHandViewer.row_activated`.
Il ouvre une fenêtre séparée à partir d'une liste de mains en base.
La base synthétique vide ne permet pas de mesurer cette ouverture.

Les zéros contestés concernent les anciens rapports de Version cités dans
#2155 et le contrôle où le premier affichage précédait le signal du minuteur.
Ils ne certifient aucun des 22 écrans. Le test des trois onglets démarre son
propre moniteur avant les ouvertures et attend après chaque affichage.
Son xfail de budget et son plafond de 1 000 ms sont conservés.
Les verdicts #1732 et #1885 restent inchangés.

## Vérification et limites

Sur l'intégration `32d`, 259 tests ont été collectés, sans erreur ni échec,
avec un xfail attendu pour le budget des trois onglets.
Les douze mutations de bureau sont détectées dans `bcb-desktop.txt` sur
l'intégration expérimentale. Le script ignore les deux mutations du premier
démarrage lorsque la proposition locale est absente de la version publiée.
Ruff passe sur les fichiers concernés. Les commandes et les sources sont
reproductibles avec `tools/measure_qt_tabs_2157.py`,
`tools/measure_version_probes_2156.py`,
`tools/reproduce_ipoker_access_2158.py` et les deux scripts de mutation.

Le fonctionnement ciblé est vérifié sur les données synthétiques.
La mesure de Version sépare le premier rendu du rapport complet.
Les autres écrans restent sensibles aux données et aux imports à froid.
Les paquets installés, Windows, les sessions Linux natives, les permissions
TCC et les corpus historiques demandent une certification séparée.
Les mesures Cocoa concernent un hôte Qt synthétique et une seule
configuration de thème et d'échelle.

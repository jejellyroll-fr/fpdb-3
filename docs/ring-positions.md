# Positions du rapport cash

Le rapport utilise les filtres appliqués de Ring Player Stats. Une observation
correspond à un acteur dans une main. Plusieurs acteurs peuvent donc partager
un identifiant de main. Les gains restent séparés par devise.

## Compteurs et couverture

La projection réservée aux positions transporte les sommes des indicateurs
`street0VPI` et `street0Aggr`, leurs occasions respectives et le nombre de
lignes dont les deux indicateurs sont connus et cohérents. Les taux sont
calculés après addition des compteurs. Une occasion nulle donne un taux
indisponible. Un taux nul exige des occasions connues. Le nombre de mains
observées reste indépendant de ces dénominateurs.

Les anciens résultats contenant uniquement des pourcentages, y compris
`-999`, ne permettent pas de retrouver les compteurs. Le réducteur conserve
les mains et les gains disponibles, mais laisse les taux indisponibles.
La couverture affichée permet de repérer les données partielles. Les blindes
nulles ou absentes sont exclues de bb/100, qui utilise la somme en grosses
blindes de chaque main couverte.

## Identités et navigation

Les codes sont interprétés selon le nombre de participants de la main. La
capacité de la table et la famille de jeu restent distinctes. Les codes
inconnus sont affichés comme non classés. Une sélection dans la table ou
la comparaison désigne la même ligne.

La liste locale utilise la requête appliquée, les codes sources, la capacité,
la position et, pour le net, la devise sélectionnée. Elle distingue main et
acteur. « VPIP sans relance » exige des indicateurs connus pour ce même
acteur et cette même main. Le Replayer reçoit uniquement l’identifiant interne
de la main. Aucun saut vers une action non vérifiée n’est proposé.

Le catalogue actuel de Study Explorer ne garantit pas la conservation de
tous les filtres de ce rapport et de son sous-ensemble. Le bouton explique
cette limite et la liste exacte reste disponible. Aucun identifiant d’étude
par défaut ni liste privée persistante n’est créé.

## Vérification

Exécuter les tests Ring Player Stats, positions, requêtes détaillées et Study
Explorer. Le test `test_position_report_engine_corpus` utilise SQLite et
accepte des bases jetables via `FPDB_TEST_POSITIONS_POSTGRESQL`,
`FPDB_TEST_POSITIONS_MYSQL` et `FPDB_TEST_POSITIONS_MARIADB`. Les tables de
test sont temporaires et propres à la connexion. Sans DSN, le moteur
correspondant est ignoré.

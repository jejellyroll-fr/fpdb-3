# FPDB-3 · Open-Face Chinese · Obsidian

[Cahier des charges PDF](FPDB-3-OFC-Cahier-des-charges-2617.pdf) · [Version Markdown](FPDB-3-OFC-Cahier-des-charges-2617.md) · [Prototype autonome](FPDB-3-OFC-Obsidian.html)

Ces documents décrivent une cible. Les captures HTML ne valident aucun rendu Qt. Pour le lot A, retenir la composition, le contraste et le comportement à faible largeur. La chronologie du prototype relève du lot B. Les fenêtres synchronisées et les comparaisons relèvent du lot C. La capture de 1 440 × 960 ne remplace pas l’essai demandé à 1 440 × 900.

![Session et Replayer côte à côte](captures/04-Demi-ecran-1366x768.png)

## Galerie

| Vue | Compact | Demi-écran haut | Large |
| --- | --- | --- | --- |
| Replayer | [640x620](captures/01-Replayer-640x620.png) | [960x1040](captures/01-Replayer-960x1040.png) | [1440x960](captures/01-Replayer-1440x960.png) |
| Session Viewer | [640x620](captures/02-Session-Viewer-640x620.png) | [960x1040](captures/02-Session-Viewer-960x1040.png) | [1440x960](captures/02-Session-Viewer-1440x960.png) |
| Study Explorer | [640x620](captures/03-Study-Explorer-640x620.png) | [960x1040](captures/03-Study-Explorer-960x1040.png) | [1440x960](captures/03-Study-Explorer-1440x960.png) |

[Capture partielle](captures/07-Capture-partielle-683x680.png) · [Historique](captures/06-Historique-768x832.png) · [Étude et Replayer](captures/05-Etude-et-Replayer-1366x768.png)

## Utilisation

Télécharger puis ouvrir **FPDB-3-OFC-Obsidian.html** dans un navigateur de bureau. Le prototype fonctionne localement. Les 13 captures PNG illustrent trois largeurs par vue, les deux fenêtres synchronisées, le panneau Historique et un résultat partiel. Les données de la session sont fictives. Les points sont des exemples saisis pour illustrer l’interface et ne proviennent pas d’un moteur de calcul. Aucune connexion à une room ou à une base de mains.

## Parcours de revue

1. Dans **Sessions**, sélectionner la main 04 à partir de la courbe ou de la liste. L’exemple présente un gain de 23 points et un cumul de 33 points à ce stade. Le bilan de la session entière reste à 32 points.
2. Choisir **Demi-écran** sur une fenêtre de 1 200 px ou plus. La vue de gauche pilote la main de droite. Changer de main avec ↑ et ↓ dans le replayer. En largeur réduite, les onglets remplacent la paire de panneaux et conservent la sélection. La liste peut défiler verticalement.
3. Activer le bouton œil pour masquer les scores, la courbe et les comparaisons. Sans ce réglage, la session et l’étude présentent des informations de fin de main. Dans le replayer seul, les scores attendent le résultat. Utiliser ← et → pour avancer ou reculer d’une étape. La barre d’espace commande la lecture hors des boutons. L’historique s’ouvre en panneau aux petites largeurs.
4. Essayer la main 03. Des lignes sont disponibles, leur propriétaire reste inconnu. La main 05 présente un résultat de Fantasy Land sans événements intermédiaires. Aucun de ces deux cas ne permet un replay chronologique.
5. Afficher la main 04 dans **Study Explorer**, résultats visibles. Au troisième tour, Hero reçoit Q♣, J♠ et 2♦. Le placement observé pose Q♣ en haut et J♠ en bas. La variante remplace une des deux cartes par la défausse. Les bordures violettes et vertes repèrent les cartes posées. Aucune recommandation, estimation d’EV ou simulation. Le comparateur est limité au troisième tour dans cette démo.
6. Filtrer les mains perdues. La liste et la couverture évoluent ensemble. Les scores portent sur huit mains, les fouls sur sept grilles attribuées, et six mains ont une chronologie. Ces dénominateurs sont différents par construction.

## Transposition Qt proposée

| Vue | Composants et comportement |
| --- | --- |
| Replayer · #2622, #2624, #2625 | Conserver le transport et la sélection de main. Construire la scène et l’historique depuis la même projection temporelle. En largeur restreinte, déplacer l’historique dans un panneau accessible. |
| Session Viewer · #2627 | Partager un identifiant persistant entre la ligne, le point de courbe et la main affichée. Séparer points et virements monétaires. Éviter les boucles entre les signaux de sélection. |
| Study Explorer · #2629, #2630 | Préserver le filtre et la main en revenant du replay. Expliquer les exclusions de chaque indicateur. Réserver la comparaison aux décisions documentées. |

Le prototype simule le partage dans une seule fenêtre. La validation de deux fenêtres PySide6 distinctes, de Windows Snap, des écrans Retina et des facteurs d’échelle reste à faire. La démo fonctionne en français, avec identités fictives, thème sombre et cartes quatre couleurs. La sélection et les favoris sont conservés en mémoire pendant la session du navigateur.

## Origine et licences

Fond, tapis, cadre et sièges Obsidian de **Beezus Fuffoon**, [FPDB-3 au commit 57e2fcb47](https://github.com/jejellyroll-fr/fpdb-3/tree/57e2fcb47f02b7b7cec861ad6cdc21e81ab195d0/gfx/replay-skins/obsidian). Les proportions et le contraste du marquage central ont été adaptés à la grille OFC uniquement dans le prototype. Les originaux se trouvent dans le répertoire Obsidian du dépôt lié ci-dessus. Prototype et SVG sous [GNU AGPL v3 ou ultérieure](https://www.gnu.org/licenses/agpl-3.0.html). Inter et Lucide sont intégrés au fichier HTML avec leurs licences. Le HTML contient le code source complet, lisible et autonome. Pour les règles d’intégration, se référer à [l’epic #2617](https://github.com/jejellyroll-fr/fpdb-3/issues/2617) et au [suivi du demi-écran #1380](https://github.com/jejellyroll-fr/fpdb-3/issues/1380).

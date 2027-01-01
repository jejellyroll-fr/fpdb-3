# FPDB-3 · Cahier des charges OFC

**Version 1.0 proposée · 1er janvier 2027 · PySide6 · Epic [#2617](https://github.com/jejellyroll-fr/fpdb-3/issues/2617)**

## 01 · Replayer OFC · Intégration Obsidian

Faire évoluer le Replayer PySide6 existant vers une consultation lisible en demi-écran. La première livraison doit préserver les grilles attribuées et les captures partielles, même sans historique exploitable.

_Repère graphique dans le kit Obsidian — 04-Demi-ecran-1366x768.png._

### Décision de livraison

**Livrer d’abord le rendu des deux états de résultat.** Le thème Obsidian doit pouvoir être activé et retiré sans changer une seule carte, un score ou une attribution. Le replay animé sera activé uniquement pour les mains dont les actions sont documentées.

| Lot | Ce que le joueur peut faire | Condition de sortie |
| --- | --- | --- |
| A · Présentation | Ouvrir une main, distinguer les données fiables, changer de thème, réduire la fenêtre. | Deux cas de référence reproductibles. Aucun contenu masqué par le décor. |
| B · Chronologie | Revoir les distributions et placements attestés, avancer et revenir sans découvrir la suite. | Test de confidentialité réussi dans chaque sortie activée. |
| C · Étude | Retrouver une main depuis la session et comparer deux placements hors ligne. | Sélection stable, calculs justifiés et cas incomplets exclus par indicateur. |

> **Limites du premier lot**  
> Aucune nouvelle capture en direct, aucun HUD OFC, aucune migration SQL pour changer de thème. Les exemples graphiques sont issus du prototype Obsidian. Ils ne constituent pas une recette de l’application Qt.

## 02 · Ce qui doit être conservé

Le constat de départ associe le retour de réalisation et une lecture de development au commit 2520980362. Identifier d’abord la révision Qt à faire évoluer.

### État des preuves

| Source | Ce qu’elle établit | Contrôle à réaliser |
| --- | --- | --- |
| Retour de réalisation | Deux rendus Qt hors écran sur des données synthétiques sont signalés. Obsidian reste à intégrer. | Récupérer le SHA de travail, les deux entrées de test et les PNG correspondants. |
| Dépôt consulté | GuiReplayer contient déjà un rendu OFC et un dessin de table par ellipse. ReplaySkinRenderer expose des couches SVG. | Comparer les méthodes à la branche de travail. Réutiliser les correctifs locaux déjà présents. |
| Prototype HTML | Les trois écrans partagent une sélection. Le mode compact affiche l’historique à la demande. | Reprendre le parcours et la hiérarchie. Mesurer les dimensions utiles dans Qt. |
| Captures SwC | Le format natif documente des points et des lignes finales parfois non attribuées. | Séparer les cas réels anonymisés des données inventées. Conserver les inconnues. |

### A0 · Établir la référence avant modification

Les deux images Qt n’étaient pas jointes au message. La comparaison visuelle avec les maquettes reste à faire. Le code local peut être plus récent que la branche publiée.

**G1 — grilles attribuées.** Conserver les noms anonymisés, sièges connus, trois lignes, positions vides, scores et éventuels paiements. Archiver l’état métier de chaque joueur indépendamment de la capture d’écran.

**G2 — propriétaires inconnus.** Relever séparément les cartes observées, le rôle de ligne connu, les incertitudes et les scores. Tester aussi le cas où aucun score n’est fourni.

> **Preuve avant / après**  
> Pour G1 et G2, fournir le même identifiant de fixture, la même taille utile, le même deck, la même langue et le même facteur d’échelle. Comparer les états métier à égalité stricte. Les différences de pixels du décor sont attendues.

### Périmètre de coordination

Rattacher la livraison à [#2617](https://github.com/jejellyroll-fr/fpdb-3/issues/2617) sous [#1013](https://github.com/jejellyroll-fr/fpdb-3/issues/1013). Garder [#178](https://github.com/jejellyroll-fr/fpdb-3/issues/178) comme référence de capture. Vérifier les réservations de Beezus avant de modifier GuiReplayer, le chargeur de thèmes ou les préférences. Travailler dans une branche et un worktree OFC isolés.

## 03 · Ce que le Replayer peut afficher

Le logiciel affiche le niveau de détail établi par la source. La présence de cartes au résultat ne suffit jamais à établir l’ordre dans lequel elles ont été posées.

| État disponible | Affichage obligatoire | Commandes autorisées |
| --- | --- | --- |
| D1 · Scores seuls | Points signés, unité et participants attestés. Afficher « Inconnu » si un champ manque. | Changer de main et consulter le détail. Aucun tour fictif. |
| D2 · Lignes partielles | Bloc distinct « Lignes sans joueur identifié ». Garder séparés propriétaire et rôle de ligne. | Inspecter les lignes. Aucun rattachement automatique à un siège. |
| D3 · Grilles finales | Grilles 3/5/5 par joueur connu, même avec zéro événement. Montrer les éventuelles lignes orphelines à part. | Accès direct au résultat. Lecture et vitesse indisponibles avec motif. |
| D4 · Historique troué | Dernière étape fiable et raison de l’interruption. Le résultat observé reste accessible séparément. | Arrêter la lecture au trou. Exiger une action explicite pour voir le résultat. |
| D5 · Historique vérifié | Chronologie ordonnée et grilles conformes aux observations finales disponibles. | Lecture, pause, pas, accès au tour et retour arrière. |

### Attribution et données manquantes

**D6.** Une rangée de trois cartes identifiée comme ligne OFC peut être classée en haut sans que son propriétaire soit connu. Pour cinq cartes sans rôle prouvé, écrire « Milieu ou bas ». Ne jamais déduire le propriétaire de l’ordre des lignes, de leur force ou du score.

**D7.** Distinguer une place vide, une carte privée masquée et une information non reçue. Une carte cachée utilise le dos du deck. Une case libre utilise un contour vide. Une donnée inconnue porte un symbole et un libellé accessible. Une main invalide selon les règles reste affichée telle quelle.

**D8.** Signaler tout doublon impossible ou conflit entre sources. Conserver les données indépendantes fiables. Tester séparément un tapis nul, un tapis inconnu et une valeur absente.

> **Séparer les unités**  
> Les points de la main, le cumul de session et le paiement monétaire ont des champs distincts. Aucune conversion implicite. Ne jamais afficher un score inconnu sous la forme « 0 pt », même en cas d’échec de lecture.

### Cas de régression à conserver

**[#2618](https://github.com/jejellyroll-fr/fpdb-3/issues/2618) et [#2619](https://github.com/jejellyroll-fr/fpdb-3/issues/2619).** Tester trois entrées anonymisées avec des attendus indépendants. Vérifier HTTP 777001 (26 cartes, +5 et −5, chronologie non prouvée), une enveloppe Pineapple à tapis inconnu (variante et points conservés) et un résumé natif compact.

**[#2620](https://github.com/jejellyroll-fr/fpdb-3/issues/2620).** Pour chaque ligne, suivre séparément la source des cartes, la preuve du propriétaire et celle de sa position. Retirer une preuve dans le test doit retirer uniquement l’attribution correspondante.

## 04 · Scène Qt et identité Obsidian

Conserver la fenêtre du Replayer, ses commandes et ses préférences. Le dessin OFC doit rester lisible avec le thème classique, le thème Obsidian et un deck quatre couleurs.

_Repère graphique dans le kit Obsidian — 01-Replayer-1440x960.png._

| Exigence | Comportement attendu |
| --- | --- |
| UI1 · Composition | À trois joueurs, placer les deux adversaires en haut et Hero en bas. À deux, centrer l’adversaire. Sans Hero établi, privilégier les sièges connus et une présentation neutre. |
| UI2 · Grilles | Réserver 3 cases en haut, 5 au milieu et 5 en bas. Centrer la ligne haute. Conserver le rang, la couleur et le symbole. Indiquer le joueur actif par son cadre et par un texte. |
| UI3 · Décor | Utiliser les couches installées de gfx/replay-skins/obsidian via ReplaySkinRenderer. Ordre de peinture proposé — fond, tapis, rail, sièges, cartes, textes et repères. Aucun logo ne recouvre les cartes. |
| UI4 · Commandes | Retirer les informations de pot, mises, blindes et équité classique sans pertinence OFC. Conserver navigation, choix de deck, préférences et raccourcis compatibles. |
| UI5 · Repli | Si un SVG manque, est invalide ou ne peut être rendu, utiliser le dessin classique correspondant. Conserver sélection, état de lecture et masquage. Tester après installation. |

> **Respect du travail de Beezus Fuffoon**  
> Réemployer les ressources distribuées, crédit et licence compris. Ne pas modifier les originaux de contrib, les skins des autres jeux ou le lanceur. Adapter la géométrie dans la scène OFC plutôt que déformer les cartes.

## 05 · Deux fenêtres, une seule sélection

Le Session Viewer et le Replayer doivent fonctionner côte à côte dans une même instance de FPDB. Chaque fenêtre adapte sa mise en page à sa propre surface utile.

_Repère graphique dans le kit Obsidian — 01-Replayer-640x620.png • 07-Capture-partielle-683x680.png._

### F1 · Réduction progressive

Réserver l’en-tête et les commandes utiles avant de calculer la table. Si l’inspecteur gêne les grilles, le remplacer par un bouton Historique et un panneau refermable. Rendre le focus à ce bouton après Échap. Séparer le défilement de la liste de celui des détails.

**Cas à corriger si encore présent.** La géométrie publiée impose 620 px de largeur intérieure et 28 px de marge de chaque côté, soit 676 px avant inspecteur. Sur une zone utile de 640 px, calculer une largeur adaptée. Interdire tout agrandissement silencieux de la fenêtre pour faire passer le test.

| Surface utile à tester | Résultat exigé |
| --- | --- |
| 640 × 620 et 683 × 680 | Les grilles de deux ou trois joueurs et la navigation restent accessibles. Le résultat partiel garde son explication et ses cartes. Aucun défilement horizontal. |
| 768 × 832 et 900 × 620 | Vérifier la hauteur contrainte, les noms longs, les libellés français et anglais et l’accès à l’historique sans recouvrir durablement la main. |
| 960 × 1 040 et 1 440 × 900 | Déployer les détails si la place le permet. Revenir au format compact sans saut de main, remise à zéro du tour ou changement de deck. |

> **F2 · Synchronisation bidirectionnelle**  
> Choisir une ligne ou un point de la courbe sélectionne la même main. Depuis le Replayer, précédent et suivant respectent le tri, le filtre et la pagination. Une seule sélection logique et un seul minuteur par action. Bloquer les flèches aux bornes.

## 06 · Préserver le point de vue du joueur

Une étape de distribution montre ce que le joueur pouvait connaître à cet instant. Le placement, la défausse et le règlement ne sont révélés qu’au moment où ils deviennent observables.

### T1 · Un état partagé par toutes les sorties

Construire une projection en lecture seule à partir de la main, du joueur observé, de l’événement courant et du mode de confidentialité. La table, les sièges, la liste, la courbe, les infobulles, le texte accessible et chaque export autorisé utilisent cette même projection. Un export sans garantie reste désactivé avec explication.

| Étape | Visible pour Hero | À exclure |
| --- | --- | --- |
| Distribution | Cartes privées de Hero effectivement reçues et grilles publiques déjà connues. | Futur emplacement, défausse à venir, cartes privées adverses et score final. |
| Placement | Cartes nouvellement posées et cases concernées. Défausse personnelle uniquement si attestée. | Défausse adverse privée, rangée future et cartes Fantasy Land non révélées. |
| Résultat | Scores observés et grilles établies. Distinguer les calculs des valeurs reçues. | Propriétaire supposé, score déduit sans règles connues ou gain monétaire inventé. |
| Retour arrière | Reconstruction déterministe de l’état demandé, y compris après un changement de thème. | Widgets, caches et textes conservant des informations de l’étape quittée. |

### T2 · Lecture et visibilité

Utiliser les flèches gauche et droite pour les étapes, haut et bas pour les mains, espace pour la lecture hors des champs de saisie. Prévoir pause, accès au début et au résultat, vitesses 0,5×, 1×, 1,5× et 2× si disponibles. Séparer le numéro de tour du numéro d’événement. Ne pas imposer un nombre fixe d’images.

**Mode étude sans révélation.** Par défaut proposé, masquer les résultats futurs dans les fenêtres liées pendant le replay. Neutraliser aussi les filtres « gagnées », les badges de foul et le classement révélateur. L’œil permet de consulter explicitement le résultat. Préserver séparément le choix d’anonymisation.

> **Test éliminatoire · deux futurs différents**  
> Créer deux historiques identiques jusqu’au tour 3, puis modifier le placement, le paiement et la défausse. Comparer les états, les textes et les rendus avant divergence avec le même thème. Exiger l’égalité, y compris après un aller-retour au résultat. Toute fuite bloque la livraison de la fonction concernée.

### Construction des états · [#2624](https://github.com/jejellyroll-fr/fpdb-3/issues/2624)

Isoler de Qt une fonction déterministe qui reçoit la main OFC, le point de vue et l’événement demandé. Une main sans tours produit un état de résultat avec les lignes réellement connues. Le thème ne modifie jamais cet état. La scène et les commandes partagées le consultent sans reconstruire les coups à partir des grilles finales.

**Recette.** Comparer un accès direct, une lecture pas à pas et un retour arrière au même événement. Exiger les mêmes cartes dans le même ordre, les mêmes informations masquées et les mêmes commandes disponibles.

## 07 · Du bilan à la décision exacte

Le Session Viewer restitue les événements observés. Study Explorer sélectionne les mains éligibles à une étude. Un résultat seul peut contribuer au bilan sans autoriser une comparaison de placements.

_Repère graphique dans le kit Obsidian — 02-Session-Viewer-1440x960.png • 03-Study-Explorer-1440x960.png._

### S1 · Session Viewer · [#2627](https://github.com/jejellyroll-fr/fpdb-3/issues/2627)

Synchroniser la courbe, le tableau et l’aperçu à partir d’une clé de main stable. Ne pas confondre rang dans la liste et identifiant externe. Différencier début inconnu, fin manquante, main suivante en Fantasy Land et prolongation confirmée. Un numéro de table seul ne définit pas la session.

**Recette de la démo.** Sur huit mains fictives, sélectionner la main 04. Son résultat est +23 points, le cumul à cet instant +33 et le bilan final +32. Changer de filtre ne doit pas rebaptiser la somme de la sélection en bilan de session. Signaler toute rupture de cumul.

### S2 · Study Explorer · [#2629](https://github.com/jejellyroll-fr/fpdb-3/issues/2629)

Montrer le numérateur, le dénominateur, les exclusions et la source de chaque mesure. Dans la démo, 8 mains ont un score, 7 ont une grille attribuée et 6 une chronologie. Un foul sur sept grilles ne se calcule pas sur huit mains. Si aucune main ne convient, afficher « Non calculable ».

**Comparateur.** La main 04 reçoit au tour 3 la dame de trèfle, le valet de pique et le deux de carreau. Le placement joué conserve la dame en haut et le valet en bas. La variante remplace le valet par le deux. Afficher les défausses, distinguer la variante du jeu réel et laisser la main enregistrée intacte.

Ouvrir l’événement choisi puis revenir à la sélection en conservant filtre, tri, page, position et main. Si la chronologie est insuffisante, laisser consulter le résultat et préciser la preuve manquante.

> **Calculs ultérieurs**  
> Pour [#2626](https://github.com/jejellyroll-fr/fpdb-3/issues/2626), versionner le profil de règles et comparer calcul et score constaté sans écrasement. Pour [#2630](https://github.com/jejellyroll-fr/fpdb-3/issues/2630), réserver les estimations aux mains terminées et documenter hypothèses, graine, échantillon et incertitude. Ne pas publier d’EV issue de la simple maquette.

## 08 · Critères de validation par lot

La recette porte sur un SHA identifié. Indiquer pour chaque cas le résultat obtenu, les preuves, la plateforme, la taille réellement mesurée et le motif de tout test non exécuté.

| Réf. | Essai à effectuer | Condition de réussite |
| --- | --- | --- |
| A1 · G1 | Même main sous classique et Obsidian, deux puis trois joueurs, observateur, deck quatre couleurs. | Même propriétaire, ligne, case et score. Aucun Hero artificiel. Rangs lisibles et grilles sans chevauchement. |
| A2 · G2 | Mélanger l’ordre des lignes, enlever les propriétaires, puis retirer le score. | Aucun siège inventé. Une ligne de cinq cartes reste indéterminée. Le score absent ne devient pas zéro. |
| A3 · Repli | Retirer un SVG dans une copie de test, basculer le thème et rouvrir le paquet installé. | Repli sans plantage, préférence conservée et commandes utilisables. |
| A4 · Fenêtres | Tester les six tailles de la page 5. Alterner OFC, Stud, Draw, Omaha multiboard et Hold’em. | Aucune action essentielle coupée, aucun défilement horizontal, aucun état résiduel, sélection synchronisée. |
| B1 · Temps | Rejouer les deux futurs divergents. Supprimer un événement et répéter une validation. | Aucune fuite, arrêt explicite à la lacune et aucune carte posée deux fois. |
| C1 · Stockage | Tester [#2628](https://github.com/jejellyroll-fr/fpdb-3/issues/2628) sur SQLite, PostgreSQL, MySQL et MariaDB, réimport et rollback compris. | Même ordre des cartes et événements, montants exacts, valeurs inconnues et identités préservées. |
| C2 · Étude | Reproduire les chiffres et le placement de la page 7, filtrer puis revenir depuis le replay. | Cohorte et sélection cohérentes. Aucun calcul de placement sur la capture partielle. |

### Pièces à fournir avec chaque PR

Joindre tests de régression, captures avant/après anonymisées, commandes, versions Qt et OS, SHA, résultats CI et mutations ciblées. Inverser une attribution, décaler une étape, remplacer une inconnue par zéro et permuter une liste après relecture. Documenter les mutants survivants et les blocages.

Séparer Qt hors écran des essais natifs Windows Snap à 100 %, 125 % et 150 %, macOS Retina et Linux. Toute plateforme non testée reste non certifiée. Isoler les PR par lot. Une validation graphique ne clôture ni les règles de jeu ni la certification des quatre bases.

### Références cliquables

- [Epic OFC et douze sous-issues · #2617](https://github.com/jejellyroll-fr/fpdb-3/issues/2617)

- [Calcul de la table OFC · GuiReplayer.py, révision 2520980362](https://github.com/jejellyroll-fr/fpdb-3/blob/2520980362e3868cb059f94a7839810a62fbe8bb/fpdb_3_legacy/GuiReplayer.py#L2195-L2229)

- [Chargeur et rendu de thèmes · replay_skin_renderer.py](https://github.com/jejellyroll-fr/fpdb-3/blob/2520980362e3868cb059f94a7839810a62fbe8bb/fpdb_3_legacy/replay_skin_renderer.py)

- [Obsidian · dessins de Beezus Fuffoon · GNU AGPL v3 ou ultérieure](https://github.com/jejellyroll-fr/fpdb-3/tree/2520980362e3868cb059f94a7839810a62fbe8bb/gfx/replay-skins/obsidian)

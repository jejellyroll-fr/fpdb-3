# Anonymiser des historiques de mains en masse

Préparez des copies de vos historiques de mains débarrassées des noms de joueurs et
des identifiants de la room, vérifiez-les et, si vous le souhaitez, rassemblez
quelques mains pour une remise privée
([#1625](https://github.com/jejellyroll-fr/fpdb-3/issues/1625)). The English version
is [here](hand-history-anonymization.md).

Tout se passe sur votre ordinateur. Rien n'est importé dans votre base, rien n'est
envoyé et vos fichiers d'origine ne sont pas modifiés. Un export réussi ne donne à
personne le droit de publier vos mains.

## Ce qui est couvert

| | Profil contributeur | Profil fixture développeur |
| --- | --- | --- |
| Usage | partage privé avec un mainteneur | écriture de fichiers de test des parsers |
| Rooms | PokerStars, client en anglais, historiques de mains de tournois (HORSE et 8-Game en premier) | les rooms indiquées comme prises en charge dans la fenêtre |
| Identifiants de la room | remplacés | conservés |
| Package de remise privée | oui | non |

Une room, une langue ou un format hors du profil contributeur est refusé, résumés
de tournois compris. L'autre profil n'est jamais appliqué à sa place. La fenêtre
indique la room reconnue pour chaque fichier ; l'aperçu dit ensuite quels
fichiers sont refusés et pourquoi. Le profil développeur est celui de
[l'outil de fixtures](../tools/anonymize_hh.py).

## Étapes

Les textes de l'interface dépendent de la langue choisie dans fpdb.

1. **Vérifiez que vous avez le droit de partager.** Gardez pour vous les originaux
   et la liste des remplacements.
2. Ouvrez **Tools → Anonymize Hand Histories…** (menu Outils) et ajoutez des
   fichiers ou des dossiers.
3. Contrôlez la room et le format reconnus pour chaque fichier, le joueur identifié
   comme Hero et les noms de remplacement. En Stud et en Razz, plusieurs joueurs ont
   une ligne « Dealt to » parce que leurs cartes visibles sont publiques : le Hero,
   c'est vous seul.
4. Lancez l'aperçu. Un lot n'est prêt que si rien ne le bloque. Lisez le message de
   chaque fichier bloqué, retirez-le ou corrigez-le, puis relancez l'aperçu.
5. Confirmez que vous avez relu les copies, les points signalés et ce qui est
   conservé.
6. Enregistrez les copies dans un nouveau dossier, hors des dossiers ajoutés.
7. Lisez le rapport de confidentialité (rédigé en anglais). Il donne les compteurs,
   les types de champs masqués et conservés, ce qui n'a pas pu être vérifié et ce
   qui permet encore d'identifier les mains.

Un exemple synthétique du type de changement attendu, avec des noms inventés :

```text
Avant :  Seat 2: MapleFox (1500 in chips)
         Seat 3: RiverOtter (1500 in chips)
Après :  Seat 2: Villain1 (1500 in chips)
         Seat 3: Hero (1500 in chips)
```

Le numéro de main, le numéro de tournoi et la table sont aussi remplacés. Les
cartes, les tapis, les mises et l'ordre des actions sont conservés, car un test en
a besoin.

## Préparer un package de remise privée

Le package est un fichier `.zip` destiné à être lu par une seule personne. Il est
facultatif.

- Choisissez des fichiers validés entiers, ou des mains entières par leur numéro
  dans le fichier. Une main n'est jamais coupée.
- Vous pouvez associer à une sélection un code de la
  [collecte de mains](https://github.com/jejellyroll-fr/fpdb-3/issues/1619), par
  exemple `S01`.
- `M02` demande des mains consécutives autour d'un changement de jeu, en général de
  deux à cinq : gardez la dernière main avant le changement et la première après.
  `M04` demande des mains consécutives.
- Enregistrez-le sous un nouveau nom, hors des dossiers ajoutés.

L'archive contient `manifest.json` (compteurs, numéros de mains, types de jeu et
codes) et les historiques choisis sous des noms neutres comme
`hands/file-0001.txt`. Elle ne contient ni original, ni liste des remplacements, ni
journal, ni capture d'écran, ni aucune des mains écartées.

Avant d'écrire le fichier, fpdb relit l'archive, analyse de nouveau les mains et les
compare à vos originaux. Si un fichier a changé depuis l'aperçu, si un contrôle
échoue ou si vous annulez, aucun package n'est créé : relancez l'aperçu.

## Proposer des mains

fpdb peut rédiger une courte proposition pour #1619. Elle contient le code et les
seules descriptions que vous choisissez dans des listes fermées (room, jeu, cash ou
tournoi, limite, niveau de mise, année, langue). Elle est en anglais, par exemple :

```text
S01 · PokerStars · Stud · tournament · FL · low stakes · 2024 · private handoff offered
```

C'est à vous de la publier ; fpdb ne publie rien. N'y ajoutez ni texte de main, ni
nom, ni identifiant, ni chemin de fichier. Contactez ensuite un mainteneur pour
convenir d'un moyen privé d'envoyer le package, comme l'explique #1619. Ne joignez
jamais un historique à une issue publique ; voir
[signaler un problème sans risque](ISSUE_REPORTING.md) (en anglais).

## Trois autorisations distinctes

Chacune s'accorde séparément et aucune ne découle de la précédente
([#386](https://github.com/jejellyroll-fr/fpdb-3/issues/386)).

| Usage | Ce qu'il signifie |
| --- | --- |
| Utilisation privée | un mainteneur lit vos mains pour vérifier un comportement. C'est le but d'un package. |
| Redistribution après revue | un extrait anonymisé et relu est publié dans le dépôt. Il faut votre accord séparé et une revue. |
| CI | un extrait est exécuté par les tests automatiques du projet. Il faut un accord spécifique. |

## Ce que l'anonymisation ne masque pas

- Quiconque a joué une main peut la reconnaître aux tapis, aux mises et aux cartes.
- Le jeu, le buy-in, les niveaux, la taille de table et les sièges peuvent suffire
  à circonscrire un tournoi.
- Les dates et heures, même décalées, conservent le rythme des mains.
- Une situation rare peut être rapprochée des archives d'une room ou d'un autre
  joueur.
- Les noms de remplacement sont cohérents : ils montrent encore qui a joué avec qui.

Relisez vous-même les copies avant de les partager.

## Limites connues

- Un joueur ou un compte déjà nommé `Hero` est refusé.
- Un joueur nommé `Transcript` dans un fichier titré, ou deux joueurs `Bob` et
  `Bob:` dans une même main, bloquent le lot.
- Un message de chat qui cite une distribution, un siège ou un en-tête de main
  bloque son fichier.
- Les fichiers UTF-16 et CP1252, les résumés de tournois et les parties en argent
  sont refusés. Un fichier refusé mais reconnu bloque tout le lot : retirez-le.
- Certaines anciennes formes d'en-tête PokerStars sont refusées.
- Si FPDB est tué, des copies de travail privées peuvent rester dans son dossier
  temporaire, lisible par votre seul compte, jusqu'à la réouverture du dialogue.
- Le profil de test laisse de côté, avec un avertissement, un fichier reconnu
  portant une autre extension, et refuse les joueurs déjà nommés comme ses
  propres pseudonymes (`Alice`, `Bob`).
- Un joueur nommé comme un mot d'une ligne d'événement (`after`, `finished`,
  `place`, `play`) bloque le lot quand une telle ligne est présente.
- Un paquet communautaire ne peut pas être écrit dans le dossier d'un fichier
  sélectionné.
- Les cartes, les montants et l'ordre du jeu sont conservés et peuvent identifier
  une partie.

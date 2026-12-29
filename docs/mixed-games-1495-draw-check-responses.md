# Draw check responses

## English

The legacy check-call/raise counters describe the first betting action after a
check. Discards and stand-pat actions remain in the hand history but are not
betting decisions. A checked-through round has no response. A response to an
opening wager and a response after an intervening raise are distinct for the
versioned check-raise counter. The latter is excluded.

The versioned counter uses the fixed-limit decision timeline for Draw when an
exact room, variant and structure profile is available. It uses the original
action order and starting stacks, including forced posts and all-in amounts.
Only a response facing a wager with a proven raise right contributes an
opportunity. A call-only all-in does not. Unknown rights, missing traces and
contradictory raises remain unknown. A recorded raise alone does not establish
the denominator. The PokerStars.COM ring 2-7 triple-draw profile establishes bet
sizes, but its cap and short-all-in rules remain unverified. Other scopes need
their own evidence-backed profiles.

The pinned native ledger in `tests/test_wave2_draw_1511_recount.py` covers
five-card draw, triple draw and Badugi. Hand 4234567890 contains a discard,
check and call; 52591619991 repeats a stand-pat, check and call across three
draws. In 35839001292 the checker folds after an intervening raise. These
observations establish legacy action counts, not unverified raise rights.
The tracked PokerStars regression hand 153148513639 checks the native
discard/check/bet/raise/re-raise/call sequence. Its first response is a raise;
the later call does not replace it. The five-card room cap is unverified.
Winamax 9250793-388-1478989461 checks stand-pat/check/call in two rounds
and stand-pat/check/fold in the third. Its raise rights remain unknown.
Synthetic profiles are used to exercise known cap and call-only cases without
asserting those rules for a real room.

New imports calculate and store the counters. Rebuilding HudCache aggregates
the stored HandsPlayers values; it does not recalculate historical hands.
Historical correction requires complete ordered actions, starting stacks and
an applicable verified profile. No automatic migration or historical repair
is performed here. Reimporting available original histories into a fresh
database is a way to recalculate without assuming missing evidence.

## Français

Les compteurs historiques décrivent la première action de mise après un check.
Les défausses et les stands pat restent dans l’historique sans constituer des
décisions de mise. Un tour passé sans mise ne comporte aucune réponse. Pour le
compteur versionné, une réponse à la mise initiale se distingue d’une réponse
après une relance intermédiaire. Cette dernière est exclue.

Le compteur versionné utilise la chronologie fixed-limit en Draw lorsqu’un
profil exact de salle, variante et structure est disponible. L’ordre original,
les tapis initiaux, les mises forcées et les montants all-in sont conservés.
Une réponse face à une mise contribue uniquement si le droit de relancer est
établi. Un all-in limité au call ne contribue pas. Les droits inconnus, les
traces manquantes et les relances contradictoires restent inconnus. Une relance
enregistrée ne suffit pas à établir le dénominateur. Le profil PokerStars.COM
ring 2-7 triple draw établit les tailles de mise, mais le cap et les règles de
réouverture sur all-in incomplet restent à vérifier. Les autres périmètres
nécessitent leurs propres profils documentés.

Le relevé natif de `tests/test_wave2_draw_1511_recount.py` couvre le five-card
draw, le triple draw et le Badugi. La main 4234567890 contient une défausse,
un check et un call. La main 52591619991 répète stand pat, check et call sur
trois tirages. Dans 35839001292, le joueur ayant checké se couche après une
relance intermédiaire. Ces observations établissent les actions historiques,
sans établir les droits de relance non vérifiés. Des profils synthétiques
permettent de tester les caps et les calls seuls sans attribuer ces règles à
une salle réelle.
La main de régression PokerStars 153148513639 vérifie aussi la séquence native
défausse/check/mise/relance/surrelance/call. La première réponse reste la
relance. Le cap de cette variante en salle reste à vérifier.
Winamax 9250793-388-1478989461 vérifie deux tours pat/check/call, puis
pat/check/fold. Le droit de relancer reste inconnu.

Les nouvelles importations calculent et enregistrent les compteurs. Reconstruire
HudCache agrège les valeurs de HandsPlayers sans recalculer les mains. Une
correction historique exige des actions ordonnées complètes, les tapis initiaux
et un profil vérifié applicable. Aucune migration ni réparation automatique
n’est effectuée ici. Une réimportation des historiques originaux disponibles
dans une base neuve permet de recalculer les valeurs sans supposer les données
manquantes.

# Stud door-card correction / Correction de la carte visible Stud

## English

For Stud High, Stud8 and Razz, the door card is the first exposed card on
THIRD. For Five Card Stud it is the first exposed card on SECOND. Later
streets, hidden cards and a shared seventh card do not replace that value.
Missing or placeholder (`0x`) first upcards stay unknown. Draw hands are not
eligible for this evidence.

The focused tests use pinned in-code hands with independently specified cards
and actions. `stud_draw_first_street_generates_stud_complete_and_call_notes`
expects two notes and door cards `8s`, `9d`; the generated result is two notes
with those exact values. `stud_first_street_notes_survive_later_street_truncation`
repeats the expected two-note result after removing each of FOURTH, FIFTH,
SIXTH and SEVENTH. `stud_door_card_ignores_shared_seventh_and_hidden_down_cards`
checks that hidden cards and a shared seventh street leave `As` and `Kh`
unchanged. Missing/placeholder and draw controls expect no Stud door-card
value. No live PT4 corpus or other backend was used for this local regression.

## Français

En Stud High, Stud8 et Razz, la carte visible est la première carte ouverte à
la rue THIRD. En Five Card Stud, elle vient de SECOND. Les rues suivantes, les
cartes cachées et la septième carte commune ne remplacent pas cette valeur.
Une carte initiale absente ou factice (`0x`) reste inconnue. Les mains de Draw
ne sont pas éligibles à cette information.

Les tests ciblés utilisent des mains codées et stables, avec cartes et actions
attendues définies indépendamment. `stud_draw_first_street_generates_stud_complete_and_call_notes`
attend deux notes, avec `8s` et `9d`; le résultat généré contient bien ces deux
notes et ces valeurs. `stud_first_street_notes_survive_later_street_truncation`
vérifie les mêmes deux notes après suppression successive de FOURTH, FIFTH,
SIXTH et SEVENTH. `stud_door_card_ignores_shared_seventh_and_hidden_down_cards`
vérifie que les cartes cachées et la septième carte commune préservent `As` et
`Kh`. Les contrôles carte absente/factice et Draw n’attendent aucune carte
visible Stud. Cette régression locale n’utilise ni corpus PT4 réel ni autre
backend.

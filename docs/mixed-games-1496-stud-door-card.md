# Stud door-card correction / Correction de la carte visible Stud

## English

For Stud High, Stud8 and Razz, the door card is the first exposed card on
THIRD. For Five Card Stud it is the first exposed card on SECOND. Later
streets, hidden cards and a shared seventh card do not replace that value.
Missing or placeholder (`0x`) first upcards stay unknown. Draw hands are not
eligible for this evidence.

The focused tests use pinned in-code hands with independently specified cards
and actions. Counts below are generated-note counts; expected card values are
asserted separately by the tests.

| Fixture ID (test) | Expected | Actual | Exclusion / control |
| --- | --- | --- | --- |
| `stud-complete-call` (`stud_draw_first_street_generates_stud_complete_and_call_notes`) | 2 notes: complete `8s`, call-complete `9d` | 2 notes with those values | None |
| `truncated-fourth` through `truncated-seventh` (`stud_first_street_notes_survive_later_street_truncation`) | 2 notes with `8s`, `9d` for each truncation | 2 notes with `8s`, `9d` in all four cases | Later streets removed by design |
| `shared-seventh-hidden-down` (`stud_door_card_ignores_shared_seventh_and_hidden_down_cards`) | Door cards remain `As`, `Kh` | `As`, `Kh` | Hidden and shared cards are not exposed evidence |
| `missing-placeholder` (`test_stud_door_card_unknown_for_missing_or_placeholder_upcard`) | Unknown (`None`) | Unknown (`None`) | Missing / `0x` first upcard |
| `draw-negative-control` (`test_stud_door_card_does_not_apply_to_draw_control`) | No Stud door card | `None` | Non-Stud family |

No live PT4 corpus or other backend was used for this local regression; these
are explicitly excluded from the evidence above, not inferred as passing.

## Français

En Stud High, Stud8 et Razz, la carte visible est la première carte ouverte à
la rue THIRD. En Five Card Stud, elle vient de SECOND. Les rues suivantes, les
cartes cachées et la septième carte commune ne remplacent pas cette valeur.
Une carte initiale absente ou factice (`0x`) reste inconnue. Les mains de Draw
ne sont pas éligibles à cette information.

Les tests ciblés utilisent des mains codées et stables, avec cartes et actions
attendues définies indépendamment. Les nombres ci-dessous sont ceux des notes
générées; les cartes attendues sont aussi vérifiées explicitement.

| ID du fixture (test) | Attendu | Observé | Exclusion / contrôle |
| --- | --- | --- | --- |
| `stud-complete-call` (`stud_draw_first_street_generates_stud_complete_and_call_notes`) | 2 notes : complete `8s`, call-complete `9d` | 2 notes avec ces valeurs | Aucune |
| `truncated-fourth` à `truncated-seventh` (`stud_first_street_notes_survive_later_street_truncation`) | 2 notes, `8s` et `9d`, pour chaque troncature | 2 notes, `8s` et `9d`, dans les quatre cas | Rues ultérieures retirées volontairement |
| `shared-seventh-hidden-down` (`stud_door_card_ignores_shared_seventh_and_hidden_down_cards`) | Les cartes restent `As`, `Kh` | `As`, `Kh` | Cartes cachées et commune exclues des preuves visibles |
| `missing-placeholder` (`test_stud_door_card_unknown_for_missing_or_placeholder_upcard`) | Inconnue (`None`) | Inconnue (`None`) | Carte initiale absente / `0x` |
| `draw-negative-control` (`test_stud_door_card_does_not_apply_to_draw_control`) | Pas de carte visible Stud | `None` | Contrôle d’une autre famille |

Aucun corpus PT4 réel ni autre backend n’a été utilisé; ils sont explicitement
exclus de ces résultats et ne sont pas déclarés validés.

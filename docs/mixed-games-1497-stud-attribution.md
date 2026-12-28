# Stud final-street call attribution

## English

The separate definitions `stud5_final_street_call_win_frequency_v1` and
`stud5_final_street_call_showdown_coverage_v1` apply only to `5_studhi`.
`StudHand` lists BLINDSANTES, SECOND, THIRD, FOURTH and FIFTH for this
variant. The fifth-street betting round is therefore stored at index 3.
Seven-card Stud lists THIRD through SEVENTH after BLINDSANTES, so its
final betting round is index 4. The existing `stud7_*` definitions retain
their meaning.

Both frequencies count distinct player-hands with a recorded call on the
variant's final betting round. A sixth-street call, a check-through, a dealt
card or a win without a call does not qualify. An early all-in followed by a
runout does not create a call. A player who calls all-in on the final round
does qualify. Shared seventh cards leave the betting round at index 4.
Multiple call rows for one player-hand count once.

The win frequency uses qualifying player-hands with `sawShowdown` set.
Its numerator counts `wonAtSD` set for the same player-hand. A positive
split-pot share counts as one win, with no fractional weighting. The coverage
metric divides qualifying player-hands with a recorded showdown by all
qualifying player-hands. An empty denominator displays N/A. These measures
depend on stored showdown flags and cannot distinguish missing outcome data
from a false win flag where an importer has already defaulted it.

The legacy `river_call_efficiency` still divides `wmsd` by `call_3`. Its
name and behavior remain unchanged for compatibility. Existing layouts retain
that key until explicitly migrated to the appropriate versioned analytics
definition. Hand-level winnings and commitments cannot establish returns
attributable to a particular call, especially with side pots and uncalled
returns. Monetary call efficiency remains unsupported.

The opt-in test `tests/test_stud_final_call_backends_1497.py` checks all four
definitions on PostgreSQL and MySQL-compatible engines with connection-local
temporary tables. Set `FPDB_TEST_STUD_POSTGRES_DSN` and/or
`FPDB_TEST_STUD_MYSQL_SOCKET` plus `FPDB_TEST_STUD_MYSQL_DATABASE` to a
test database. MySQL user and password can be supplied through
`FPDB_TEST_STUD_MYSQL_USER` and `FPDB_TEST_STUD_MYSQL_PASSWORD`. Run with
`python -m pytest -o addopts= tests/test_stud_final_call_backends_1497.py`.
Unset backends are skipped. This checks SQL semantics on synthetic rows,
including duplicate calls, unknown outcomes and unrelated variants.

## Français

Les définitions `stud5_final_street_call_win_frequency_v1` et
`stud5_final_street_call_showdown_coverage_v1` concernent uniquement
`5_studhi`. Dans `StudHand`, le tour FIFTH porte l’index 3 après
BLINDSANTES, SECOND, THIRD et FOURTH. En Stud à sept cartes, SEVENTH porte
l’index 4. Les définitions existantes `stud7_*` conservent leur sens.

Les mesures comptent les mains distinctes par joueur avec un call enregistré
au dernier tour de mise de la variante. Un call de sixième street, un tour
sans mise, une carte distribuée ou une victoire sans call ne qualifient pas
la main. Un all-in précoce suivi d’un runout ne crée aucun call. Un call
all-in au dernier tour est inclus. Une septième carte commune conserve
l’index 4. Plusieurs lignes de call pour le même joueur et la même main
comptent une fois.

La fréquence de gain retient les mains qualifiées avec `sawShowdown` et
compte celles dont `wonAtSD` est vrai. Une part positive d’un pot partagé
vaut un gain entier. La couverture rapporte les showdowns enregistrés à
toutes les mains qualifiées. Sans dénominateur, le résultat est N/A. Ces
mesures dépendent des indicateurs stockés et ne distinguent pas une donnée
absente d’un gain faux si l’importeur lui a déjà attribué une valeur par défaut.

La clé historique `river_call_efficiency` conserve le calcul `wmsd / call_3`
pour compatibilité. La migration des configurations vers une définition
versionnée reste explicite. Les montants globaux de la main ne permettent pas
d’attribuer un retour à un call précis, notamment avec des pots secondaires
ou des mises rendues. L’efficacité monétaire reste indisponible.

Le test optionnel `tests/test_stud_final_call_backends_1497.py` vérifie les
requêtes sur PostgreSQL et MySQL avec des tables temporaires propres à la
connexion. Les variables de connexion et la commande figurent ci-dessus.
Un moteur non configuré est ignoré. Les lignes sont synthétiques et couvrent
les appels répétés, les résultats inconnus et les autres variantes.

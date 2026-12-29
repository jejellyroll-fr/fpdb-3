# Mixed Games #1499: scalar draw decision definitions

## Rule `draw_exchange_count_v1`

The definitions `pat_n`, `d1_n`, `d2_n`, `d3p_n`, `d3_n`, `d4_n`,
`d5_n`, `avg_draw_n` and `unknown_draw_n` use explicit `stands pat` and
`discards` action rows from draw games, numbered by the existing
`draw_number` dimension. The suffix `n` is the draw round; the D prefix names
the number of cards exchanged.

For `pat_n`, `d1_n`, `d2_n`, `d3p_n`, `d3_n`, `d4_n`, and `d5_n`, the
denominator is an explicit draw decision in round n with a known exchange
count. The numerator is respectively 0, 1, 2, 3 or more, exactly 3, exactly 4,
or exactly 5 exchanged cards. `d3p_n` includes every known legal count from 3
through 5. The buckets PAT, D1, D2 and D3+ are disjoint and exhaustive for
known counts within the variant's exchange limit.

`avg_draw_n` is the arithmetic mean of known exchanged-card counts in the
round. PAT contributes zero. `unknown_draw_n` counts explicit decisions whose
exchange count is absent or invalid; it is not included in the frequency or
mean denominator. No decision row means no result (N/A), while a returned
frequency with no numerator events is zero percent. The grouped
`draw_decision_distribution` keeps its count contract and the same category
capabilities, so replay drill-down and grouped research views do not show
illegal rounds or exchange counts.

The capability map is fail-closed. `27_1draw`, `a5_1draw` and `fivedraw` allow
one round and up to five exchanges. `27_3draw`, `a5_3draw`, Badacey and
Badeucey allow three rounds and up to five exchanges; Badugi allows three
rounds and up to four exchanges. The five-card limit for Badacey/Badeucey
matches `Card.games` and the `Hand.join_holecards` hand size; SQL does not
confuse a five-card hand with Badugi's four-card hand. Categories outside this
verified map produce no legal draw round or exchange count until capability is
established. Drawmaha decisions currently lack a distinct persisted draw-street
index in analytics rows, so their round is UNKNOWN rather than inferred by
counting earlier decisions. An exchange count above the variant cap is unknown
and cannot contribute to PAT, D1–D5, D3+, or the mean.

Example: for known PAT, D1, D2 and D4 plus one unknown decision in a game
allowing four-card exchanges, PAT/D1/D2/D3+ are each 1/4, mean is 1.75, and
unknown coverage is one. Counterexample: an absent second-draw row is not PAT
and does not enter a second-round denominator.

Only an explicit `stands pat` row supplies PAT. A `discards` row with a zero,
negative, absent or invalid count is unknown; zero is never promoted to PAT
from a count field. The values are read from imported `HandsActions` rows and the existing draw
ordinal. No historical columns or migrations are added. Existing data with a
missing `numDiscarded` remains unknown; these definitions do not infer PAT
from an absent or zero default outside the explicit stand-pat action.

## Validation evidence

The pinned `triple_draw.txt` fixture is imported into a fresh database. Its
first-draw decisions reconcile as PAT 0, D1 1, D2 2, D3+ 0, mean 5/3 and
three known decisions. The second round is PAT 1, D1 1, mean 0.5 over two
decisions; the third is PAT 2 and mean 0 over two. Tests also change a discard
count to missing and zero, and check unknown coverage, an absent round, a
non-draw control, and the grouped zero bucket. A HUD integration test
selects `avg_draw_1`, computes 2 cards over one decision, and checks that a
minimum sample of two returns the no-data state. These tests run against the
SQLite backend. The lifecycle tests additionally exercise saved custom packs,
Qt HUD cells, minimum samples, incremental imports and cache rebuilding.
An opt-in SQL test runs the scalar and grouped queries on PostgreSQL and
MySQL-compatible engines using connection-local synthetic tables. Set
`FPDB_TEST_DRAW_POSTGRES_DSN` and/or `FPDB_TEST_DRAW_MYSQL_SOCKET` plus
`FPDB_TEST_DRAW_MYSQL_DATABASE` to a test database and run
`python -m pytest -o addopts= tests/test_draw_scalar_backends_1499.py`.
Optional MySQL credentials use `FPDB_TEST_DRAW_MYSQL_USER` and
`FPDB_TEST_DRAW_MYSQL_PASSWORD`. A full live poker-client HUD session
and private corpus cases remain unverified.

A five-hand manifest variant of the pinned fixture gives one first-draw
decision each for PAT, D1, D2, D4 and unknown. Expected and observed groups are
`{0: 1, 1: 1, 2: 1, 4: 1, unknown: 1}`; known scalar denominator is 4,
PAT/D1/D2/D3+/D4/D5 counts are 1/1/1/1/1/0, mean is 1.75 and unknown
coverage is 1. A single-draw category excludes decisions in rounds two and
three; Badugi includes legal four-card exchanges and excludes five-card
exchanges. The Merge all-in-on-second-draw fixture also confirms that
round-three zero discard counts stay unknown (two unknown decisions, zero
known PAT decisions).

## Documentation française

### Règle `draw_exchange_count_v1`

Les définitions `pat_n`, `d1_n`, `d2_n`, `d3p_n`, `d3_n`, `d4_n`, `d5_n`,
`avg_draw_n` et `unknown_draw_n` utilisent les lignes explicites `stands pat`
et `discards` des jeux Draw, ordonnées avec la dimension `draw_number`. Le
suffixe `n` désigne la manche de tirage; le préfixe D désigne le nombre de
cartes échangées.

Pour `pat_n`, `d1_n`, `d2_n`, `d3p_n`, `d3_n`, `d4_n` et `d5_n`, le dénominateur
est une décision explicite de la manche n dont le nombre d’échanges est connu.
Le numérateur correspond respectivement à 0, 1, 2, 3 ou plus, exactement 3,
exactement 4 ou exactement 5 cartes échangées. PAT, D1, D2 et D3+ sont des
classes disjointes et exhaustives dans la limite d’échange de la variante.

`avg_draw_n` est la moyenne arithmétique des comptes connus de cartes
échangées; PAT vaut zéro. `unknown_draw_n` compte les décisions explicites dont
le compte est absent ou invalide; elles ne figurent ni dans le dénominateur des
fréquences ni dans celui de la moyenne. Sans ligne de décision, le résultat est
N/A; une fréquence observée sans événement au numérateur vaut 0 %. La
distribution groupée `draw_decision_distribution` conserve son contrat de
comptage et les mêmes capacités par catégorie, pour ne pas afficher de manches
ou d’échanges illégaux dans les vues groupées et le détail de relecture.

La table des capacités est fermée par défaut. `27_1draw`, `a5_1draw` et
`fivedraw` autorisent une manche et cinq échanges au plus. `27_3draw`,
`a5_3draw`, Badacey et Badeucey autorisent trois manches et cinq échanges au
plus; Badugi autorise trois manches et quatre échanges au plus. Cette limite
correspond à `Card.games` et à la taille de main de `Hand.join_holecards`.
Les décisions Drawmaha n'ont pas encore d'index de street distinct persistant
dans les lignes analytics; leur manche reste UNKNOWN au lieu d'être déduite en
comptant les décisions précédentes. Les catégories non vérifiées ne produisent
aucune manche ni aucun compte légal. Les décisions après la limite de manches
sont regroupées avec une manche inconnue; un compte supérieur à la limite du
jeu devient inconnu et ne contribue ni aux fréquences PAT/D1–D5/D3+ ni à la
moyenne.
Les tests de cycle de vie couvrent SQLite, les packs personnalisés sauvegardés,
les cellules Qt, les seuils et la reconstruction après import incrémental.
Le test SQL optionnel couvre PostgreSQL et MySQL sur des tables temporaires.
Les variables de connexion et la commande figurent ci-dessus. Une session
HUD avec client de poker et les corpus privés restent non vérifiés.

### Résultats de la fixture

La fixture `triple_draw.txt`, importée dans une base neuve, donne au premier
tirage PAT 0, D1 1, D2 2, D3+ 0, moyenne 5/3 sur trois décisions connues. Au
deuxième tirage, PAT vaut 1, D1 vaut 1 et la moyenne est 0,5 sur deux décisions.
Au troisième, PAT vaut 2 et la moyenne vaut 0 sur deux décisions. Les tests
vérifient aussi un compte absent ou égal à zéro, la couverture inconnue, une
manche absente, un contrôle hors Draw et le groupe historique des comptes nuls.
Le test d’intégration HUD sélectionne `avg_draw_1`, calcule 2 cartes sur une
décision et retourne l’état sans données quand le minimum d’échantillon vaut
deux.

Une variante de la fixture à cinq mains fournit une décision de premier tirage
pour PAT, D1, D2, D4 et un compte inconnu. Les groupes attendus et observés sont
`{0: 1, 1: 1, 2: 1, 4: 1, inconnu: 1}`; le dénominateur connu vaut 4, les
comptes PAT/D1/D2/D3+/D4/D5 valent 1/1/1/1/1/0, la moyenne vaut 1,75 et la
couverture inconnue vaut 1. La fixture Merge « all-in au deuxième tirage »
confirme aussi que deux comptes nuls au troisième tirage restent inconnus et
ne deviennent pas des décisions PAT. Le contrôle `27_1draw` ne produit aucun
résultat pour les deuxième et troisième tirages; le contrôle Badugi conserve
les échanges de quatre cartes et classe un échange de cinq cartes comme
inconnu.

### Mixed-variant denominators

The four main buckets share the same known-decision denominator. Exact D5
applies to five-card variants only. In a mixed selection, its denominator
excludes Badugi decisions, so it can differ from the main buckets. A
Badugi-only selection has no D5 sample. Reconcile exact buckets within a
single eligible variant or a selection of five-card variants.

### Dénominateurs entre variantes

Les quatre classes principales partagent le même dénominateur de décisions
connues. D5 concerne uniquement les variantes à cinq cartes. Une sélection
mixte exclut donc les décisions Badugi du dénominateur D5, qui peut différer
de celui des classes principales. En Badugi seul, D5 est N/A. Pour rapprocher
les classes exactes, utiliser une variante admissible ou une sélection de
variantes à cinq cartes.

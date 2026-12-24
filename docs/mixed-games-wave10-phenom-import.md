# Phenom Triple Draw import evidence

## Supported scope

The importer accepts the observed fixed-limit 2-7 Triple Draw cash text
format in USD, with a 12-character lowercase hexadecimal hand ID, explicit
matching small and big blind posts, a summary and a supported pot collection.
It preserves draw outcomes without assigning voluntary or automatic intent.
It rejects unrecognized games, incomplete hands, conflicting draw counts,
malformed amounts or cards and other ID widths. A third nominal big blind is
accepted only when its poster checks before the first aggression. A malformed
record is isolated from adjacent hands. Visible replacements are preserved
with unknown placeholders when the discarded cards are not identified. No Phenom rule profile is activated.

The hexadecimal ID is stored as its integer value in the existing BIGINT
column. Within this strictly fixed-width format the mapping is one-to-one,
including leading zeroes. The original ID is recovered with
`format(siteHandNo, "012x")`. Database hand IDs remain separate.

## Evidence and limits

The public PokeitCo/fpdb-chaz [cash sample](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt)
was examined on 24 December 2026. Its SHA-256 is
`609ecd1530086486ea55c8991033718a7fd9780a558aee5c620245691f91dc83`.
It contains one hand, two players, four observed exchanges across two
completed draws, and a fold before the third draw. The source is a public
third-party repository containing anonymized examples. Independent provenance
and redistribution permission have not been established. The raw sample is
therefore excluded from this repository. The committed tests use independently
authored synthetic data.

An isolated SQLite import of that sample stored one hand, a repeat import
stored zero, and a HudCache rebuild preserved the Research rates, ledger and
matrix. The observed Fold vs Pat result was 1/1. Opening and raise rights
remained unknown without a rule profile. This is partial evidence for one
cash hand, with no cross-backend production certification. The committed
synthetic tests also cover multiway all-in draws and split payouts. Walks,
short blinds, other export versions, native replay navigation and dedicated
PostgreSQL/MySQL parity for Phenom remain unverified. The public sample does
not establish an approved license or an identified client version.

The PokeitCo/fpdb-chaz [A-5 tournament sample](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/tour/Phenom/Draw/A5-3-Draw-6max-MTT-202605.txt)
has SHA-256 `f7be25a4f9e567994c036553a1c2bd98071525ee8c2147d6217eed288a54e7df`.
Its tournament identifier is a UUID. The existing `Tourneys.siteTourneyNo`
BIGINT cannot represent every UUID losslessly, so tournament import is
rejected. An authorized A-5 cash export and its usage permission are still
needed to verify A-5 cash support. An authorized tournament export plus
lossless tournament identity storage are needed for tournament support.

[Phenom rules](https://phenompoker.com/rules/draw/) describe draw and betting
behavior, while the [replayer guide](https://phenompoker.com/help/poker/hand-history-replayer-search-and-image-download/)
documents image exports. Neither establishes the complete raw text grammar
or the presence of timeout cause in an export. The
[Hand2Note release note](https://hand2note.com/Blog/News/whats-new-in-hand2note-4-1-262)
corroborates native import availability without specifying its fields.

## Résumé français

| Format | État |
|---|---|
| 2-7 Triple Draw Fixed Limit, cash USD | Import limité au format observé, un exemple public contrôlé sur SQLite |
| A-5 Triple Draw, cash | Export natif autorisé encore nécessaire |
| A-5 Triple Draw, tournoi | Identifiant UUID incompatible avec la colonne BIGINT actuelle |
| Autres variantes, limites et anciens formats | Non pris en charge |
| Origine volontaire ou automatique du PAT | Inconnue sans preuve explicite |

Les droits de redistribution de l’exemple public restent à établir. Aucun
profil de règles de production n’est activé.

## Synthetic persistence and navigation checks

`tests/test_phenom_research_navigation.py` imports the independently authored
one-hand example into disposable databases, checks duplicate handling and
cache reconstruction, and follows a player-filtered, reverse-sorted Research
ledger to the matching Replayer frame. The selected Fold vs Pat rows are
unsupported observations in this example. Navigation does not certify their
statistical eligibility. The test verifies the same ledger action numbers and
states on each backend.

SQLite runs by default. Server checks require explicit opt-in via
`FPDB_TEST_PHENOM_TEMP_DATABASES=postgresql,mysql` and loopback servers with
permission to create and drop the scratch database `fpdb_wave10_phenom_navigation`.
Creation fails if that name already exists, and cleanup only drops a database
created by the current test. Concurrent runs on the same server are unsupported.
Configure
`FPDB_PHENOM_POSTGRES_PORT`, `FPDB_PHENOM_POSTGRES_USER`,
`FPDB_PHENOM_MYSQL_PORT` and `FPDB_PHENOM_MYSQL_USER`. Optional password
variables use the corresponding `_PASSWORD` suffix. Use dedicated disposable
servers only. Run `uv run pytest -q -s tests/test_phenom_research_navigation.py`.

Five fresh one-hand imports per backend were timed around `runImport()`,
excluding database creation and cache rebuild. Local macOS, Python 3.12,
SQLite, PostgreSQL and MariaDB through the MySQL driver were used. Median and
nearest-rank p95 in milliseconds were SQLite 23.235 / 33.083, PostgreSQL
59.587 / 67.353, and MariaDB 9.294 / 10.931. Five samples and a single
synthetic hand cannot establish throughput or production performance.
Oracle MySQL and native-hand parity remain unverified.

## Vérification synthétique des bases et de la navigation

Les cinq répétitions utilisent une main synthétique et une base jetable neuve.
L’import seul est chronométré. Les médianes et p95 en millisecondes sont
23,235 / 33,083 pour SQLite, 59,587 / 67,353 pour PostgreSQL et
9,294 / 10,931 pour MariaDB via le pilote MySQL. La création de la base et la
reconstruction du cache sont exclues du temps mesuré. Les tests vérifient
également le doublon, la reconstruction et la navigation depuis le registre
Research filtré et trié vers le Replayer. Les serveurs doivent être dédiés et
jetables. Ces résultats ne certifient ni les historiques natifs, ni MySQL
Oracle, ni les performances en production.

# Phenom Triple Draw import evidence

## Supported scope

The importer accepts the observed fixed-limit 2-7 Triple Draw cash text
format in USD, with a 12-character lowercase hexadecimal hand ID, explicit
matching small and big blind posts, a summary and a supported pot collection.
It preserves draw outcomes without assigning voluntary or automatic intent.
It rejects unrecognized games, incomplete hands, conflicting draw counts,
malformed amounts or cards, extra blind posts and other ID widths. A malformed
record is isolated from adjacent hands. Visible replacements are preserved
with unknown placeholders when the discarded cards are not identified. No Phenom rule profile is activated.

The hexadecimal ID is stored as its integer value in the existing BIGINT
column. Within this strictly fixed-width format the mapping is one-to-one,
including leading zeroes. The original ID is recovered with
`format(siteHandNo, "012x")`. Database hand IDs remain separate.

## Evidence and limits

The public [cash sample](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt)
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

The [A-5 tournament sample](https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/tour/Phenom/Draw/A5-3-Draw-6max-MTT-202605.txt)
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

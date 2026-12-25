# Wave 10 database parity

Two historical A-5 cash hands from KingsClub and Merge were imported into
fresh isolated databases. The test compares normalized rates and decision
ledgers, round and draw-evidence filters, duplicate import, HUD cache rebuild,
and idempotent feature migrations.

| Backend | Environment | Result |
| --- | --- | --- |
| SQLite | Temporary local file | Passed |
| PostgreSQL | Dedicated PostgreSQL 16.16 instance | Passed, identical normalized results |
| MariaDB | Dedicated MariaDB 13.1.2 instance via the MySQL driver | Passed, identical normalized results |
| MySQL | No dedicated MySQL instance available | Not verified |

The live run passed 9 tests across the configured backends and filter cases.
This does not establish MySQL server parity or production room rules. The
opt-in test initializes tables only after verifying that the live schema is empty.
Use only a newly provisioned disposable database
with the `fpdb_wave10_` prefix and the variables described in
[the non-regression report](wave10-nonregression.md).

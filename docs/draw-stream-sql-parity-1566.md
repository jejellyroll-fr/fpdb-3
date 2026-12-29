# Draw Research SQL parity

Use the isolated Wave 9 harness with the stream checks enabled.

```sh
python tools/wave9_database_parity.py --engines sqlite postgresql mariadb mysql \
  --mysql-binary /path/to/mysql-8.4/bin/mysqld --stream-parity
```

The harness starts private local servers and rejects an incorrect MySQL
version. See [the harness setup](mixed-games-1500-wave9-database-parity.md)
for dependencies and isolation details. Each engine prints its version and
driver, and the complete reference digest must agree across engines.

The stream checks compare complete reports and paged decision, transition and
detail rows after initial import, incremental import, duplicate import, cache
and situations rebuild, and reconnect. They cover player and game filters,
empty results, unknown rules, and different page sizes. A deliberately broken
batch query must fall back to individual reads. A committed action identity
edit must change the ledger, and restoring it must recover the original report.
The synthetic rule profile is a test control, not a room certification.

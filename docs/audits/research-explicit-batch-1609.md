# Explicit Research batch reads (#1609)

Draw Research uses named reads for game information, hero seat, players, hand
metadata, actions, showdown, cashout and splash. Each batch query has an
explicit projection and bound internal hand IDs. Single-hand consumers retain
their existing queries and decoding. The batch reader removes the leading
hand ID before passing rows to the existing reconstruction code.

Reads are split at 900 IDs or the SQLite connection's lower parameter limit.
Repeated IDs are deduplicated. Action order is retained within each hand.
Optional read failures fall back to individual queries with PostgreSQL
savepoints. The materialized Draw report records fallback counts by operation
and exception type when a fallback occurs.

The regression tests compare each operation against single-hand reads and
exercise missing rows, repeated IDs, parameter splitting, query formatting,
fallbacks and lot boundaries. The native test is opt-in and refuses nonempty
databases. The scoped workflow provisions disposable PostgreSQL 16 and MySQL
8.4 services for that test.

Local validation used SQLite, PostgreSQL 16.16 and MariaDB 13.1.2. MySQL 8.4
still requires the workflow run. Other Research game families and unsupported
reads remain on their existing paths.

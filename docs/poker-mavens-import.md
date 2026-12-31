# Poker Mavens offline tournament import

The command imports supported tournament Hold'em text histories from a local
file. PM7 unversioned and PM8 headers are supported. Other games and incomplete
hands are rejected individually when their boundaries can be identified.
Live HUD integration and automatic detection are outside this command.

Use an existing fpdb configuration with an upgraded database. Supply the stable
server identity, its IANA time zone, the tournament buy-in currency and the
table size from the source. These values cannot always be determined from the
text. For example

~~~sh
python -m fpdb_3_legacy.poker_mavens_cli history.txt --config HUD_config.xml \
  --server-scope my-server --timezone UTC --buyin-currency USD --max-seats 6
~~~

Add `--declare-native` only for an original history from that server. Without
this declaration, the imported hands remain ineligible for statistical caches.
The command preserves the source hand and tournament tokens in the database.
Repeated imports recognize the same scoped identities. A conflicting identity
is skipped and reported. The command exits with a nonzero status if any hands
are invalid or conflicting, including when other hands were stored.

Use a private local file and configuration. Do not share source histories or
server identifiers in public issue reports. SQLite is covered by the import
regressions. PostgreSQL and MySQL require separate backend validation.

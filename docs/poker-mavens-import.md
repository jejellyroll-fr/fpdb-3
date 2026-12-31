# Poker Mavens offline tournament import

The command imports supported tournament Hold'em text histories from a local
file. PM7 unversioned and PM8 headers are supported. Each hand is checked on
its own, so one rejected hand does not affect its neighbours. Complete hands
of another game or version are counted as unsupported. These include
fixed-limit Stud, Razz and Draw, Omaha and 6+Hold'em, and versions after PM8.
Truncated or inconsistent hands are counted as invalid. Live HUD integration
and automatic detection are outside this command.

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
are invalid, unsupported or conflicting, including when other hands were
stored.

Hand chips and tournament prizes are kept apart. Lines such as a finishing
place with a prize do not change a hand's chip results, and no tournament
rank or payout is recorded from them. Cards shown as `??` stay unknown. A
client copy may list hole cards for its viewer only.

Use a private local file and configuration. Do not share source histories or
server identifiers in public issue reports. SQLite is covered by the import
regressions. PostgreSQL and MySQL require separate backend validation.

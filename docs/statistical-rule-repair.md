# Statistical rule repair

## Readiness by rule and hand

`statistical_readiness` classifies an explicit scope using the calculation
producer's evidence and current source revisions. It returns one status per
rule, version and hand. A missing result remains pending, a changed source or
rule version is stale, and a failure never becomes a zero-frequency result.
Exclusion requires an evaluated reason. The report performs no writes and does
not publish results or stamp the database. Database-wide version metadata alone
cannot establish per-hand readiness.

The preview in `statistical_repair` does not run at startup. The public repair
entry point always raises before accessing the database. This change delivers
read-only inventory and preview only. It does not enable historical writes,
automatic version stamping or Research version display.
Its rule versions are independent of analytics extractor versions. A missing
marker means the historical rule is unknown. A higher recorded version is
never downgraded. The initial version defines the intended rule contract,
not a claim that existing rows were calculated with it.

| Rule | Stored player fields | Required evidence |
|---|---|---|
| Squeeze | `street0_SqueezeChance`, `street0_SqueezeDone` | Ordered preflop actions, live posts, stacks, legal raise rights |
| Opener four-bet | `street0_4BChance`, `street0_4BDone` | Original opener, current aggressor, reopening and responsive opponents. Generic fields also include other four-bets, so a family rederiver must preserve their attribution |
| Direct continuation-bet response | `foldToStreet{1,2,3}CB{Chance,Done}` and the flop/turn/river C-bet action enums | Ordered wagers, prior-street aggressor and intervening raises |
| Check-raise V2 | `street{1,2,3,4}CheckRaise{Chance,Done}V2` | Prior check, first response, live price, stack and responsive opponents |

The marker transition is unknown (no marker) to version 1 for each family.
A recorded version newer than 1 is rejected. The following cache keys are
derived from the repository's `CACHE_KEYS`, `SESSION_CACHE_KEYS` and
`HUDCACHE_EXTRA_KEYS`. The identifiers below refer to stored columns, not
display labels.

| Rule | Marker | HudCache keys | CardsCache / PositionsCache keys | On-demand recalculation sufficient |
|---|---|---|---|---|
| Squeeze (#1448, #1498) | `statistical_rule_squeeze` | `street0_SqueezeChance`, `street0_SqueezeDone` | Same pair | No for persisted counters |
| Opener four-bet (#1448) | `statistical_rule_opener_four_bet` | `street0_4BChance`, `street0_4BDone` | Same pair | No for persisted counters |
| Direct C-bet (#1498) | `statistical_rule_direct_cbet` | `foldToStreet{1,2,3}CB{Chance,Done}` and `cnt_{f,t,r}_{face,call,raise}_cbet` | `foldToStreet{1,2,3}CB{Chance,Done}` | No for persisted counters and HUD enum totals |
| Check-raise V2 (#1605) | `statistical_rule_check_raise_v2` | `street{1,2,3,4}CheckRaise{Chance,Done}V2` | No V2 keys in these caches | No for persisted player and HUD counters |

The C-bet enum characters in HandsPlayers are converted into HUD counters;
CardsCache and PositionsCache do not store these enum-derived counters.
Session caches also need rebuilding where they contain affected keys.
Use `rebuild_hand_caches(commit=False)` inside the caller's transaction
and verify the resulting tables before marking versions current. An
on-demand explanation alone does not replace persisted values.

These are statistical changes. Parser corrections need independent source
verification. A missing or misparsed forced post cannot be repaired by
rebuilding a cache from the old player flags. Monetary and tournament
identity corrections are outside this coordinator.

## Effects on displayed rates

A certified repair can change the numerator, denominator or both for the
affected players. Squeeze and four-bet rates, fold-to-direct-C-bet rates, and
Check-Raise V2 rates where a consumer supports them can move in either
direction. HUD and Research values derived from the repaired fields change
after their caches are rebuilt. Consumers using a different historical
definition do not automatically adopt V2. Hands requiring reimport remain
unrepaired until their source histories can be reimported.

## Recovery boundary

The preview reads IDs and saved actions without writing. Missing actions,
legacy action identity and missing wager sizes require reimport. A present
stream is only a candidate for replay. A family-specific assessor must
establish completeness, supported rules and exact attribution before declaring
any hand repairable. The default preview deliberately reports
`replay_required` for otherwise plausible streams. It does not infer a
negative decision from missing evidence.

The test-only transaction harness exercises the intended repair contract. A future
production implementation requires an exclusive maintenance lock, a verified
backup reference, explicit confirmation and a whole-database preview.
The caller supplies the family rederiver, player-row verification, cache
rebuild and cache verification on the same connection. No callback may commit.
The test harness repeats the preview under the lock, applies only assessed
changes, rebuilds dependent caches and verifies them before advancing markers.
Cancellation and write, verification or commit failure roll back the
transaction. A completed second run performs no writes.

For a release, first verify each family against a clean import on a disposable
copy. Rebuild HudCache, CardsCache and PositionsCache using the existing
hand-cache rebuild when affected, and verify any session caches as well.
Keep the original histories unchanged. If source evidence is incomplete,
restore from a verified backup and reimport the affected hands when possible.
Do not invoke the coordinator until the family-specific assessor and rederiver
have been implemented and certified for the relevant database backend.

The implementation supplies coordination and read-only inventory, with
SQLite maintenance locking and read-only assessment tests on SQLite,
PostgreSQL, MariaDB and MySQL. Server repair still requires a verified
backend-specific maintenance lock that permits the dedicated MySQL
assessment connection to read committed data. It does not yet provide
production family rederivers, server maintenance locks, automatic import
stamping or Research display integration. Those remain release prerequisites for enabling
historical repair.

## Disposable certification

Run `python -m tests.helpers.repair_certification` with
`FPDB_W2_SQL_CONFIG` pointing to a private JSON file. The file maps
`postgresql`, `mysql84` and `mariadb` to objects containing `host`
(loopback only), `port`, `database`, `readonly_database`, `user` and
`password`. Each database must be empty and named `fpdb_w2_repair_...`.
The SQLite case uses a temporary file. Server clean imports use the separate
`readonly_database` before the read-only transaction tests run. The runner rejects missing, skipped or
failed required cases and verifies the actual server version before use.
The regular test suite can skip server cases when no configuration is supplied.

The test oracle reconstructs supported NLHE squeeze decisions from the betting
timeline and compares a separate clean import only in assertions. It exercises
the transaction harness, not a production rederiver, backup verifier or server
maintenance lock. Production writes remain disabled.
Enabling them requires a separate change with certified family rederivers,
backup restoration bound to the locked snapshot, native maintenance locks,
crash recovery and Research version handling.


## NLHE squeeze reconstruction

`squeeze_rederivation.rederive_nlhe_squeeze` reconstructs squeeze chance and
completion from the pre-action timeline of a parsed NLHE hand. It requires
verified source seats and rejects unknown reopening decisions. The comparison
helper requires independent confirmation that the saved source is complete
and that player identities match. Without that confirmation it reports
`replay_required`. Missing or inconsistent player rows require reimport.

The regression test compares all 78 hands of the repository PokerStars
fixture with the existing parser statistics and checks nonzero opportunities
and completions. Additional fixtures cover short stacks and absent responders.
The comparison also checks a deliberately changed flag and missing rows.

This is a read-only building block. Historical databases may lack verified
source seats or complete action evidence. A valid action sequence alone
cannot prove completeness. No historical database is automatically assessed
as repairable, and production writes remain disabled. Certification against
saved rows and clean imports on each supported backend, source verification,
and the maintenance and backup safeguards remain necessary before release.

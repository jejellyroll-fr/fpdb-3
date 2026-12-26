# Statistical rule repair

The opt-in coordinator in `statistical_repair` does not run at startup.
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

These are statistical changes. Parser corrections need independent source
verification. A missing or misparsed forced post cannot be repaired by
rebuilding a cache from the old player flags. Monetary and tournament
identity corrections are outside this coordinator.

## Recovery boundary

The preview reads IDs and saved actions without writing. Missing actions,
legacy action identity and missing wager sizes require reimport. A present
stream is only a candidate for replay. A family-specific assessor must
establish completeness, supported rules and exact attribution before declaring
any hand repairable. The default preview deliberately reports
`replay_required` for otherwise plausible streams. It does not infer a
negative decision from missing evidence.

The repair entry point requires an exclusive maintenance lock, a verified
backup reference, explicit confirmation and a whole-database preview.
The caller supplies the family rederiver, player-row verification, cache
rebuild and cache verification on the same connection. No callback may commit.
The coordinator repeats the preview under the lock, applies only assessed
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

The initial implementation supplies coordination and read-only inventory,
with synthetic SQLite transaction tests. It does not yet provide production
family rederivers, a native maintenance lock, automatic import stamping or
Research display integration. Those remain release prerequisites for enabling
historical repair.

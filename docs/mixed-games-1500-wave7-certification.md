# Wave 7 — Mixed Games / Draw Advantage certification

## Release status

**Partial certification; #1500 remains open.** Wave 7 resolves the reviewed decision-population, response-denominator, source-provenance, matrix identity and Replay-key defects. Known synthetic and fixture-supported rates can be reconciled at decision grain. PokerStars.COM raise-cap/reopening facts and a production A-5 rules profile remain unverified, so dependent production response metrics must remain `UNKNOWN` and must not be reported as zero.

The candidate is based on the current `development` revision and preserves the existing Wave 6 history. The integration branch and final tested SHA are recorded in the PR. The checkout, stash and other campaign worktrees were left intact.

## Seven metrics and certification boundary

| Metric | Decision and denominator | Wave 7 evidence | Production status |
| --- | --- | --- | --- |
| Bet Draw Advantage | Legal opening bet/check decisions where hero drew fewer cards than the sole responder | Exact draw-count comparison, same-round context, independent oracle and persisted ledger reconciliation | Supported only where source draw evidence and rules are known |
| Bet Draw Disadvantage | Same opening decision grain, hero drew more | Independent oracle, strict comparison boundary and persisted reconciliation | Supported only where source draw evidence and rules are known |
| Equal Draw | Same opening decision grain, exact counts equal | Independent oracle and persisted reconciliation | Supported only where source draw evidence and rules are known |
| Bet Pat vs Draw | Explicit PAT against observed positive draw | PAT provenance cases distinguish explicit PAT from missing or zero discard count | Supported only with explicit PAT and known opposing draw |
| Fold vs Pat | Fold/call/raise responses to the opening bet by a same-round known PAT bettor | Recorded raises remain known non-fold responses even when raise rights are unknown; explicit impossible actions remain unknown | Production response population excludes unsupported/unknown contexts |
| Raise Pat vs Draw | Legal response raises by PAT hero against drawing bettor | Synthetic legal-cap fixture; observed action and rights are kept distinct | `UNKNOWN` where production cap or reopening is unverified |
| Check-Raise Draw Disadvantage | Legal raise after check, with hero drawing more than the same-round bettor | Synthetic fixture and independent response oracle; intervening action preserved | `UNKNOWN` where production cap or reopening is unverified |

Every persisted decision has a database hand key and preserves the external site hand identifier separately. Filtered populations select decision identities while reconstruction retains full-hand context. Duplicate same-round source draw records remain ambiguous instead of collapsing to a single opponent count. Missing, invalid and unsupported evidence do not become measured zeroes.

## Fixed Limit and variant boundaries

The 2–7 profile records rule provenance, street bet sizing and tri-state raise-rights policy. Public PokerStars materials support the game's draw sequence and Fixed Limit sizing structure, but do not establish the target .COM cash raise cap, heads-up exception timing, short all-in reopening threshold, or accumulation rules. The production resolver therefore leaves the dependent rates unknown. See [Wave 7 rule evidence](mixed-games-1500-wave7-rule-evidence.md).

A-5 remains a separate variant. No verified room, jurisdiction, format and applicable rule source were found, so no production A-5 rate is certified. #1500's complete acceptance criteria are not met; do not close it or re-label this partial result as complete.

## Validation evidence

The hand-authored Wave 7 oracle covers independent expected outcomes for all seven metrics, UNKNOWN versus UNSUPPORTED, minimum-sample behavior and the Fold-vs-Pat response denominator. Mutation probes detected changes to strict comparison boundaries, PAT handling, bet-versus-raise classification, unknown-right recorded raises, population filtering, multiway counting, unknown-to-zero conversion, round matching, Fixed Limit all-in thresholds, future information, duplicate provenance and database-versus-site Replay identity.

The focused integrated and Qt test suites, typing, lint, and translation evidence are recorded in the final PR update. The complete local non-Qt suite was started but interrupted early after it entered unrelated campaign tests; it is not claimed as passed. SQLite is the local persisted integration backend. PostgreSQL/MySQL were not run locally because a disposable isolated server namespace was not established; no existing database service was inspected or used. Remote CI must be checked on the exact final commit before merge.

## Follow-up

- Obtain authoritative, context-specific PokerStars.COM 2–7 cash evidence for cap, heads-up timing and short all-in reopening before enabling production response rates ([#1548](https://github.com/jejellyroll-fr/fpdb-3/issues/1548)).
- Identify a real supported A-5 room/context and matching dated rules before resolving its production profile ([#1549](https://github.com/jejellyroll-fr/fpdb-3/issues/1549)).
- Keep #1500 open until its original acceptance criteria, including both items above, are demonstrated.

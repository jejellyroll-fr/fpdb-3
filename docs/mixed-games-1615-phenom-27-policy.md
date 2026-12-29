# Phenom 2-7 Triple Draw Fixed Limit cash candidate

## Evidence snapshot

Version `phenom-27-3draw-fl-ring-evidence-v1` records the [Phenom Draw
rules](https://phenompoker.com/rules/draw/), accessed 2026-12-28. The
[operator terms](https://phenompoker.com/terms-of-service) identify the operator
and license. The license does not establish a hand's jurisdiction. The rules
page supplies no effective date. The version identifies an evidence snapshot.

| Property | Evidence and scope |
| --- | --- |
| Rounds 1–4 | Small, small, big, big for 2-7 Triple Draw |
| Cap | Four bets or raises per round, excluding the big blind |
| Cash exception | No cap when the betting round starts with two players |
| Tournament exception | Two remaining in the tournament field, outside this candidate |
| All-in population | Unknown whether an all-in player counts for the exception |
| Partial raises | Threshold, cap charge and cumulative reopening unknown |

The parser supports the observed USD cash header and explicit posts. Its
normalized `sb` and `bb` values for the 50/100 example are 50 and 100.
The candidate's small and big betting amounts are 100 and 200. This sizing
mapping is exercised on an independently authored synthetic header. The
[source index](https://github.com/jejellyroll-fr/fpdb-3/issues/1558) identifies
`313c5cee418a` as the native format example, `ebac37187c93` as an intervening
call before a raise, and `9542e684fcac` as the 1.50 → 1.92 → 2.42 sequence.
The observed raise cannot establish a reopening threshold or cap policy.
The source index and prior isolated import are evidence for the observed
format only. Raw third-party histories are not redistributed here.

The [capability matrix](wave10-room-capabilities.csv) lists each property,
its source and observation date, and the remaining activation blockers.
The tournament timing row records evidence only and does not enable tournaments.
`parser_scope_status` describes native parser coverage only. Official values
are observations from the access date, with an unknown effective interval.
Sizing, decision rights and hand jurisdiction remain unverified. The USD
scope and activation blockers apply to every row of this candidate.

## Verification and activation

The tests exercise the four-bet boundary, round-start population, an all-in
third player, synthetic date and jurisdiction boundaries, conflicting
versions, and a synthetic short-all-in sequence. Synthetic activation is
limited to tests. The production candidate remains disabled until applicable
jurisdiction, effective interval and native decision verification are
established. Unknown-dependent rights remain unknown. A-5, tournaments,
other currencies and other limit types stay outside this candidate.
The existing SQL and Research suites remain the persistence controls.

## Français

Le candidat 2-7 cash USD reste désactivé. Les règles officielles précisent
les tailles et le plafond. La juridiction applicable, la date d’effet et les
droits de relance après un tapis partiel restent inconnus. Les tests de
politique synthétiques ne prouvent pas ces règles de salle.

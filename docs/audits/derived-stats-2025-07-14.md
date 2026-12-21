# Audit of the July 2025 `DerivedStats` refactor

Tracked in [#968](https://github.com/jejellyroll-fr/fpdb-3/issues/968). The
refactor is [53dc251](https://github.com/jejellyroll-fr/fpdb-3/commit/53dc2512d75a47fbe8248e63d9577db18c575e25),
compared here with its parent
[9581048](https://github.com/jejellyroll-fr/fpdb-3/commit/9581048810a422089dc6fb4e19046b5fee81a59d).

The audit includes a method-by-method source inventory, current implementation
mapping, high-risk semantic checks, regression links, and a mutation pilot.
Findings fixed by later PRs are marked separately from the remaining execution
limitations at the end of the report.

## Dispositions

Obtained by reading both versions of each function.

| Method at 53dc251 | Disposition | What changed |
| --- | --- | --- |
| `streetXRaises` | fixed regression | Counting started at the blinds and antes instead of preflop. Fixed by [#1004](https://github.com/jejellyroll-fr/fpdb-3/pull/1004); stored rows are repaired by [#1006](https://github.com/jejellyroll-fr/fpdb-3/pull/1006). |
| `calc34BetStreet0` | non-semantic | Logging, named constants, `elif` chain rewritten as `if` + `continue`. |
| `aggr`, `bets`, `raises`, `calls` | non-semantic | f-strings, renamed local, docstrings. |
| `folds` | non-semantic | `flag is True` became `flag`; the flag is a boolean. |
| `calcSteals` | non-semantic at 53dc251 | Types, an `if stealer` guard that always holds, `elif` after `break`. Rewritten since on purpose (raise first in, #796). |
| `vpip` | fixed regression | The walk and sitting-out opportunity rule was dropped; fixed in [#1018](https://github.com/jejellyroll-fr/fpdb-3/pull/1018), as detailed below. |

## Full method inventory and current mapping

The audit script below reports 44 changed, added, or removed definitions. The
table assigns a disposition to each. “No regression found” means the source
comparison and the named current tests agreed with the independent behavior
described here; it does not claim that every game variant has a database
round-trip test.

| Historical definition | Current implementation | Disposition and evidence |
| --- | --- | --- |
| `__init__`, `getStats`, `_buildStatsInitializer` | `DerivedStats.py` | Intentional initialization/schema work. Defaults are pinned by `test_derived_stats_initializer.py`; walk/sit-out opportunity semantics were restored in #1018. |
| `_raise_invalid_run_it_times_error` (added) | `derived_stats_allin.py` | Intentional input validation for invalid run counts; covered with board/run-it-twice cases. |
| `aggr`, `bets`, `calls`, `raises` | `derived_stats_base.py` | No behavioral delta found: local-name/string formatting and doc changes; action counters are asserted by golden/action-event tests. |
| `folds` | `derived_stats_base.py` | `is True` became truthiness; initialized and persisted flags are booleans. Golden and action-event tests cover its consumer. |
| `countPlayers` | `derived_stats_base.py` | Intentional implementation of a historical `pass`; returns the number of hand players. Import and round-trip tests consume the count. |
| `pfba`, `pfbao` | `derived_stats_base.py` | Filter and ordering logic retained; `limit_actions` renamed `limit`, and `unique` became keyword-only. The graph shows only two internal callers of `pfbao` (`playersAtStreetX`, `setPositions`) and both use the current signature; utility tests cover ordered and non-unique results. |
| `firstsBetOrRaiser`, `lastBetOrRaiser`, `noBetsBefore` | `derived_stats_base.py` | The refactor dropped `completes` from aggression, and `noBetsBefore` returned true when the player never appeared. Both differences are corrected in PR #1029; Stud `completes` and absent-player cases are pinned by `test_completes_count_as_aggression`. |
| `betStreet` (removed) | Inline first-action check in `derived_stats_postflop.calcCBets` | Replaced by a first non-discard action check; covered by c-bet done tests. |
| `foldTofirstsBetOrRaiser` (removed) | Inline responses after the c-bet in `calcCBets` | Replaced by per-player response scanning; golden check-raise case and fold-to-c-bet tests cover the distinction. |
| `calcCBets` | `derived_stats_postflop.py` | Confirmed regression, fixed by PR #1029: the refactor reused the preflop raiser for every street and credited bets after prior aggression. Current calculation carries the prior street's last aggressor and requires an unbet opportunity. Tests cover a checked-through flop/delayed turn c-bet, a changed flop aggressor, barrels, real hands, and golden expectations. |
| `calcCheckCallRaise` | `derived_stats_postflop.py` | Per-player action scan replaces action-stream checker tracking. The independent rule is “checked before the first bet, then called/raised when next facing it”; current check-call/raise fixtures cover each outcome. No mismatch found in these cases. |
| `calc34BetStreet0` | `derived_stats_preflop.py` | No semantic delta found: the `elif` chain becomes independent branches whose prior branches `continue`; constants name the same raise levels. Hand-counted Stud and Hold’em opportunity tests, plus mutation pilot, cover it. |
| `calcCalledRaiseStreet0` | `derived_stats_preflop.py` | Executable behavior is unchanged; only prose/comments changed. |
| `calcSteals` | `derived_stats_preflop.py` | The historical refactor itself is equivalent: the small-blind branch follows a big-blind branch that always breaks; the empty-string sentinel is guarded. Later raise-first-in changes are intentional (#796). Blind opportunity/outcome mutations are caught by `test_steal_opportunities.py`. |
| `vpip` | `derived_stats_preflop.py` | Confirmed regression, fixed by PR #1018: a big blind walk and a sit-out incorrectly retained VPIP/aggression opportunity defaults. `test_vpip_walk.py` checks synthetic and imported hands; `test_derived_stats_vpip.py` covers voluntary action and all-in blinds. |
| `assembleHands` | `DerivedStats.py` | Reorganized orchestration, guarded logging and totals. No independent output mismatch found in golden, import, and database round-trip tests. |
| `assembleHandsPlayers` | `DerivedStats.py` | Player rows now rely on the shared initializer and explicit ordered calculations; #967's start-stack source regression was separately fixed in PR #1027. Coverage includes effective-stack, action-event, VPIP, cash-out-fee, and golden tests. |
| `assembleHandsActions` | `derived_stats_actions.py` | Safer street iteration, explicit all-in action ID, and logging/error handling. Action IDs and all-in events are covered by `test_action_events.py`, importer, and DB tests. |
| `assembleHandsPots` | `derived_stats_allin.py` | Pot/rake assembly remains a high-risk path with current side-pot, cash-out, cap-table, multi-board and database-round-trip coverage. No surviving mismatch was identified in those cases. Decimal/rake edge cases beyond fixtures remain a limitation. |
| `awardPots` | `derived_stats_allin.py` | Rewritten as best-effort evaluation, but current call graph has no callers (`trace_path(awardPots, inbound)` returned none). It does not affect current imports. Reconnect only with separate split-pot/run-it-twice review. |
| `assembleHandsStove` | `derived_stats_allin.py` | Equity rows follow current board and all-in inputs; covered by all-in EV, stove, and run-it-twice tests. No mismatch found in current fixtures. |
| `getAllInEV` | `derived_stats_allin.py` | The July rewrite lost layered side-pot/street accounting; current implementation restores per-pot eligibility and all-in street timing (#836). Side-pot and short-stack tests cover the current implementation. |
| `getAllInEVDraw` (added) | `derived_stats_allin.py` | Intentional draw-game implementation; returns no EV where future draws were unknown at all-in. Draw all-in fixtures cover supported timing. |
| `getBoardsDict`, `getBoardsList` | `derived_stats_allin.py` | Current complete-board-per-run behavior fixes the refactor's street/board shape and run-it-twice split errors. Run-it-twice and pot-evaluation fixtures cover shared flop and numbered turn/river runs. |
| `assembleHudCache` | `DerivedStats.py` | Empty body replaced by a docstring; no calculation was added or removed. |
| `playersAtStreetX` | `derived_stats_hands.py` | Rewritten survivor/fold/all-in walk. Current action, showdown, and golden fixtures cover street counts and last-to-act position; incomplete and variant-specific histories remain limited. |
| `streetXRaises` | `derived_stats_hands.py` | Confirmed street-index regression fixed by #1004; persisted hand rows repaired by #1006. Hand-counted Hold’em/Stud and repair-vs-import tests cover it. |
| `setPositions` | `derived_stats_players.py` | Position walk retained with guards and formatting changes; heads-up, Stud bring-in, straddle, and position fixtures cover supported cases. |
| `calcEffectiveStack` | `derived_stats_players.py` | Confirmed regression fixed in PR #1027 for #967: starting stacks now take precedence over end-of-hand stacks. Expected cents (160/425/200) are asserted from the Winamax side-pot history. |
| `getHands`, `getHandsActions`, `getHandsPlayers`, `getHandsPots`, `getHandsStove` | `DerivedStats.py` | Getters preserve the tuple/list API and their call sites. No consumer regression found. |
| `calcFoldToOtherRaisedStreet` (added) | `derived_stats_postflop.py` | New separate fold-to-bet/raise statistic pass; current golden deviation remains documented and pinned, rather than silently changing expected outputs. |

The source inventory includes both split and moved methods. The source-graph
mapping was taken from the current `issue-968` checkout after indexing it; the
report does not infer a current implementation from line numbers in the 2025
file.

### Reproducible source inventory

From the repository root, run:

```bash
uv run --extra test-no-gui python tools/derived_stats_ast_diff.py \
  --base 9581048810a422089dc6fb4e19046b5fee81a59d \
  --target 53dc2512d75a47fbe8248e63d9577db18c575e25
```

Pass `--function DerivedStats.calcCBets` (or another qualified historical
method) to print the parent/target source diff. The tool uses `git show`, strips
locations and annotations, and reports docstring-only versus executable AST
changes. The hand-history differential for `calcSteals` and `vpip` used
extracted historical functions and identical imported hand states; that
one-off runner is not committed because static analysis flags execution of
extracted source. Its reported dataset is `regression-test-files/cash`, and its
counts and affected fields are recorded below. A general baseline-vs-target
full-application runner remains unavailable; current behavior is tested with
independent fixtures instead of treating old output as the oracle.

## Mutation pilot

One fault at a time was put into the current source, then the same tests were
run:

```bash
python -m pytest tests/test_hand_street_raises.py tests/test_repair_hand_raises.py \
    tests/test_analytics_golden_datasets.py tests/test_stud_34bet.py \
    tests/test_three_bet_opportunities.py
```

"Before" is the same command on the tests as they stood after #1006, so without
`test_three_bet_opportunities.py` and the tests added with this pilot.

### Raise counts (`derived_stats_hands.streetXRaises`)

| Fault | Edit | Before | After |
| --- | --- | --- | --- |
| R1, the 53dc251 shift | read `actionStreets[i]` instead of `actionStreets[i + 1]` | caught | caught |
| R2, shift the other way | read `actionStreets[i + 2]` | caught | caught |
| R3, completions ignored | drop `"completes"` from the counted actions | **survived** | caught |
| R4, bets ignored | drop `"bets"` from the counted actions | caught | caught |

R3 survived because no hand whose counts were asserted had a stud completion. It
is now pinned by a Full Tilt stud hand counted by hand: (2, 2, 1, 1, 1).

Changing the guard `i + 1 < len(actionStreets)` to `<=` is an equivalent mutant:
the resulting `IndexError` is suppressed and the count stays zero. It was run
and, as expected, no test fails.

### 3-bet opportunity and 3-bet (`derived_stats_preflop.calc34BetStreet0`)

| Fault | Edit | Before | After |
| --- | --- | --- | --- |
| T1, opportunity omitted | set `street0_3BChance` only when the player raises | caught | caught |
| T2, wrong player | credit `street0_3BDone` to the opener | caught | caught |
| T3, wrong denominator | also set `street0_3BChance` for a player who can open | **survived** | caught |
| T4, opportunity never closed | do not raise the bet level after the 3-bet | caught | caught |

T3 survived because the golden manifest only asserts opportunities that exist,
never that a player has none. `tests/test_three_bet_opportunities.py` compares
the whole set of players with an opportunity, and with a 3-bet, for three hands.

## Repair compared with a fresh import

`test_the_repair_gives_what_a_fresh_import_stores` imports a Hold'em hand and a
stud hand with the shifted calculation put back, runs the repair, and compares
the result with a new import by the current code and with the counts made by
hand. The affected versions stored the stud hand as (0, 2, 2, 1, 1), without its
seventh street; the repair recovers (2, 2, 1, 1, 1) from `HandsPlayers`.

## Differential run: `calcSteals` and `vpip`

Both versions of each function (9581048 and 53dc251) were run on every hand
of `regression-test-files/cash`, from the same state, and every stored player
and hand column was compared. This harness is not committed: it executes
extracted source, which the repository's static analysis refuses.

- `calcSteals`: no difference.
- `vpip`: 264 hands differ, all in `street0VPIChance` and `street0AggrChance`.
  263 are walks: the big blind is alone at the table once everyone has folded,
  never acts, and the parent set both columns to `False`. 53dc251 leaves them at
  their initial `True`. One is a player sitting out, treated the same way. The
  pre-#1018 code did this: on
  `Stars/Flop/LHE-10max-USD-1.00-2.00-200508.hero.takes.a.walk.txt` the big blind
  reads `street0VPIChance = 1`, `street0AggrChance = 1`.

The effect was a larger denominator for VPIP and PFR in every hand a big blind
walks. Independent tracker documentation excludes a walk from VPIP/PFR
opportunities: [Hold'em Manager support](https://forums.holdemmanager.com/showthread.php?p=2258382&s=b8abf48cf996962023021e266271544d&t=490642&viewfull=1)
states that a walk gives no VPIP or PFR opportunity and that only the last
preflop raiser can continuation bet. PR #1018 restored the walk and sit-out
rules; `tests/test_vpip_walk.py` now asserts the synthetic cases and imports
the archived Stars walk history. The `=1` value above describes the pre-fix
development version, not current behavior.

## Mutation pilot, second batch

Same method, on the current source, with:

```bash
python -m pytest tests/test_derived_stats_vpip.py tests/test_stud_steals.py \
    tests/test_analytics_golden_datasets.py tests/test_action_enum_hud_stats.py \
    tests/test_derived_stats_initializer.py tests/test_steal_opportunities.py
```

### Steals (`derived_stats_preflop.calcSteals`)

| Fault | Before | After |
| --- | --- | --- |
| S1 the cutoff is not a steal seat | caught | caught |
| S2 the steal is not recorded | caught | caught |
| S3 success credited to the folder | caught | caught |
| S4 big blind fold counted as a defence | caught | caught |
| S5 big blind has no fold-to-steal opportunity | **survived** | caught |
| S6 small blind always has the opportunity | **survived** | caught |
| S7 small blind fold counted as a defence | caught | caught |
| S8 big blind re-raise not recorded | **survived** | caught |

The survivors had no hand in which a blind answers a steal and the answer is
not a fold. `tests/test_steal_opportunities.py` covers a steal folded to, a
steal re-raised by the big blind, a pot folded to the small blind, and an open
from a seat that is not a steal seat, for all six players each time.

### VPIP (`derived_stats_preflop.vpip`)

| Fault | Before | After |
| --- | --- | --- |
| V1 a stud completion is not voluntary | **survived** | caught |
| V2 a call is not voluntary | caught | caught |
| V3 players counted wrongly | caught | caught |
| V4 a folded blind keeps the opportunity | caught | caught |
| V5 a blind who called then folded loses VPIP | caught | caught |
| V6 an all-in blind keeps the opportunity | caught | caught |
| V7 a bomb pot is not recognised | **survived** | caught |
| V8 any player's action counts | caught | caught |

V4 was not a fault: a folded blind must keep the opportunity. The rule it checked
left a small blind, who cannot check, with only the hands they played, so their
VPIP always read 100%. It came with the 2026 import of the source, after the
refactor audited here, and #1440 removed it; the tests now assert the opposite.
Hands imported before #1440 still store the missing opportunity, so their VPIP
remains wrong until the blind-opportunity repair runs or those histories are
reimported. A fresh import is the reference result.

V6 passed on a post the parsers never write: the rule compared the amount posted
with `"allin"`, so on real hands an all-in blind kept both opportunities. #1440
reads the all-in flag of the post instead, and Database > Repair Walk Opportunities
corrects the stored hands that kept their actions.

## Persisted data and remaining limits

These values are stored per hand in `HandsPlayers`; updating calculation code
does not rewrite rows already imported. The current targeted repairs cover
street raise counts (#1006). The effective-stack fix (#1027), the walk/sit-out
fix (#1018), and the continuation-bet fix (#1029) apply to fresh imports; an
analytics-only rebuild does not recalculate those source fields. No automatic
destructive migration or mass reimport was included. Existing affected rows
need a targeted repair or replacement/reimport of those histories, followed by
a HUD-cache refresh. For folded blind opportunities, run Database > Repair Blind
Opportunities or reimport the affected histories; fresh-import values are the
reference. A repair is not yet provided for effective stack or c-bet fields;
street raise counts have a repair path (#1006).

The audit tests high-risk calculations with hand-counted and golden fixtures,
but it does not exhaust every poker variant, malformed history, currency, or
database backend. It did not execute the entire application at both historical
commits. Those are explicit limits on the equivalence claim, not evidence that
the untested combinations match.

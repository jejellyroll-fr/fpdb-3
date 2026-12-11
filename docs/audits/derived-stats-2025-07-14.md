# Audit of the July 2025 `DerivedStats` refactor

Tracked in [#968](https://github.com/jejellyroll-fr/fpdb-3/issues/968). The
refactor is [53dc251](https://github.com/jejellyroll-fr/fpdb-3/commit/53dc2512d75a47fbe8248e63d9577db18c575e25),
compared here with its parent
[9581048](https://github.com/jejellyroll-fr/fpdb-3/commit/9581048810a422089dc6fb4e19046b5fee81a59d).

This is a first, partial pass: the raise counters and the preflop 3-bet. It is
not the method-by-method inventory the issue asks for.

## Dispositions

Obtained by reading both versions of each function.

| Method at 53dc251 | Disposition | What changed |
| --- | --- | --- |
| `streetXRaises` | fixed regression | Counting started at the blinds and antes instead of preflop. Fixed by [#1004](https://github.com/jejellyroll-fr/fpdb-3/pull/1004); stored rows are repaired by [#1006](https://github.com/jejellyroll-fr/fpdb-3/pull/1006). |
| `calc34BetStreet0` | non-semantic | Logging, named constants, `elif` chain rewritten as `if` + `continue`. |
| `aggr`, `bets`, `raises`, `calls` | non-semantic | f-strings, renamed local, docstrings. |
| `folds` | non-semantic | `flag is True` became `flag`; the flag is a boolean. |

Not examined here: `__init__`, `assembleHands`, `assembleHandsPlayers`,
`assembleHandsActions`, `assembleHandsStove`, `getAllInEV`, `getBoardsList`,
`getBoardsDict`, `awardPots`, `assembleHandsPots`, `setPositions`, `vpip`,
`playersAtStreetX`, `calcSteals`, `calcCBets`, `calcCheckCallRaise`,
`countPlayers`, `pfba`, `pfbao`, `calcEffectiveStack` (see
[#967](https://github.com/jejellyroll-fr/fpdb-3/issues/967)),
`firstsBetOrRaiser`, `lastBetOrRaiser`, `noBetsBefore`, and the removed
`betStreet` and `foldTofirstsBetOrRaiser`. This list comes from comparing the
syntax trees without docstrings and annotations, so some of these may differ
only in form.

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

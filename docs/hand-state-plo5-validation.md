# PLO5-high Research validation, slice 1 (#1281)

This page records **validation evidence only**. It does not enable PLO5 in the
classifier, `HandStates`, the Study Explorer, preflop JSON export, or any other
consumer. `CLAIMED_HOLE_COUNTS` remains `{4}`, `CLASSIFIED_GAMES` remains
`{"holdem", "omahahi"}`, and the extractor remains at version 4. PLO6, Hi/Lo,
range-relative metrics, PreflopAdvisor#63 and the #1279 export handoff are out
of this slice.

The reproducible harness is `tools/hand_state_plo5_validation.py`; the
independent expectations are in `tests/test_hand_state_plo5_validation.py`.
No production module imports the harness.

## Versions and the unchanged gate

| Check | Evidence in this slice |
| --- | --- |
| Engine pin | `pypoker-eval` **1.3.6**, read from `pyproject.toml`; changing the pin requires new validation |
| Native feature shape | `hand_features_version()` and `HAND_FEATURES_VERSION` are **1** |
| Stored vocabulary | `hand_strength` extractor version **4**; the pair-detail mapping covers every native enum; draw and blocker bits still match their catalogues |
| Engine hole counts | `{4, 5, 6}`: the adapter can read all three |
| Claimed hole counts | **`{4}`**, unchanged |
| Classified games | **`{"holdem", "omahahi"}`**, unchanged; both `5_omahahi` and `6_omahahi` still raise `UnsupportedGame` |
| Production flush mapping | `native_flush_draws` still raises `UnsupportedFlushDraw` for every five-card hand because its mapping is verified for four cards only |

The single-card and batch native paths return the same typed record for every
fixture. A missing backend skips the engine tests; a backend with the wrong
feature version fails them.

The PLO5 fixtures compare the existing per-suit `_suit_draws` helper with a
second implementation and separately pin each expected draw set from the Omaha
draw rules. This checks the helper on five-card holes without routing PLO5
through `native_flush_draws` or the production classifier. It does not
establish a public PLO5 mapper or enable stored Research output.

## Independent fixtures

Every fixture has five distinct known hole cards and a distinct postflop board.
Expected values are written from Omaha's **exactly two hole and three board**
rule, not captured from the production classifier. The 65 tests cover:

| Area | Independent witnesses |
| --- | --- |
| Two-plus-three | one heart on a three-heart board is not a flush; two hearts complete it. One hole card cannot complete a board straight; adding the second completes it |
| Made hands | all nine native categories: high card, pair, two pair, trips, straight, flush, full house, quads and straight flush |
| Pair and board detail | top pair, top set, top two pair, the board's own pair and trips, and trips on a paired board |
| Straight draws | a wrap with 20 unseen outs, a four-out gutshot, backdoor straight structure, and no draw on the river |
| Flush and combo draws | flush+wrap is a combo; flush+gutshot is not; a made straight can have a flush redraw |
| Per-suit flush state | hearts and spades can simultaneously be nut and ordinary draws behind the engine's single aggregate state |
| Blockers | nut flush, nut straight, paired board, and the deliberate distinction between native `top_card` and fpdb's `overcard_blocker` |
| Refusals | a duplicate in the hole or board, a board/hole shared card, a `__` placeholder, and a partial hand refused by the projection |

The projection has a separate, explicitly named per-suit reference model for
draws. Its zero unsupported count is **not** a claim about the production
mapper, which still refuses PLO5 as stated above.

## Nutness: direct enumeration, not a sample

The reference calls `best_hand_value` for **every five-card opponent holding**.
The faster projection counts five-cliques over the same pair values. Each case
below requires the two implementations to agree with each other and with the
hand-written band and exact counts.

| Witness | fpdb-style band | Holdings beaten | Eligible holdings | Native `is_nuts` |
| --- | --- | ---: | ---: | --- |
| Trip aces on `Ah Kd 7c` | `nuts` | 1,086,008 | 1,086,008 | true |
| Threes full of deuces while holding the remaining trey | `nuts` | 1,063,868 | 1,086,008 | **false** |
| Ace flush with only one beating straight flush | `near_nuts` | 840,788 | 850,668 | false |
| Second-nut flush | `strong` | 792,619 | 850,668 | false |
| Nut straight under the flushes | `medium` | 599,256 | 850,668 | false |
| Nine high with a wrap | `weak` | 648 | 1,086,008 | false |

The full-house row is the denominator difference in one hand. No opponent can
hold quad threes because the player holds the last trey needed, so the
fpdb-style opponent-holding answer is `nuts`. Native `is_nuts` counts the
player's own cards as available and answers false. The native flag is not
silently substituted for the fpdb-style band.

The eligible denominators are exact:

| Street | Cards unavailable to an opponent | Five-card holdings |
| --- | --- | ---: |
| Flop | 3 board + 5 own = 8, leaving 44 | C(44,5) = **1,086,008** |
| Turn | 4 board + 5 own = 9, leaving 43 | C(43,5) = **962,598** |
| River | 5 board + 5 own = 10, leaving 42 | C(42,5) = **850,668** |

Each holding has ten two-card combinations. These are the populations a later
production nutness implementation must count, not the four-card populations
used by PLO4.

## Time and memory measured on 2026-12-19

Platform: **Apple M5**, Darwin 27.0.0 arm64, **Python 3.13.13**, engine 1.3.6.
The command was:

```bash
python tools/hand_state_plo5_validation.py --repeats 3
```

The deterministic corpus has 12 boards and eight five-card hands per board:
**96 projection attempts**. The first repeat clears the pair-value cache; the
next two retain it. All **96/96 completed**, with zero unsupported cases **in
the independent projection**.

| Repeat | Cache | Wall time | Attempted hands/s | Seconds/hand | New Python allocations peaked at | Process RSS high-water |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | cold | 102.398 s | 0.938 | 1.067 | 1.714 MiB | 60.078 MiB |
| 2 | warm | 100.373 s | 0.956 | 1.046 | 0.023 MiB | 60.078 MiB |
| 3 | warm | 96.910 s | 0.991 | 1.009 | 0.023 MiB | 60.078 MiB |

RSS began at 59.422 MiB and reached 60.078 MiB, a 0.656 MiB high-water increase.
The `tracemalloc` column is the peak of **new Python allocations tracked during
that repeat**, not total process memory; RSS is the process high-water mark.
A one-hand `cProfile` run attributed approximately 1.669 s of 1.885 s to the
exact nutness count, so nutness is the dominant measured component.

These wall times are one run on a **shared development machine**, not a
controlled benchmark. The same 65-test module subsequently took 16.66 s in one
run and 45.81–62.12 s in five hash-seed runs while other sessions were active;
the load average reached 21.78. Use an idle runner for any accepted performance
gate and do not compare timings captured under different loads.

These are **projection measurements, not an end-to-end rebuild benchmark and
not a performance-gate pass**. No latency or memory budget has been accepted.
The harness opens no database and writes zero rows. In particular, it does not
measure extraction, versioned storage, migration, rebuild idempotency, source
hand drilldown, or SQLite/PostgreSQL parity.

## What remains before any PLO5 claim

1. Validate and explicitly map the production per-kind draw vocabulary,
   including aggregate/ambiguous flush states. The existing per-suit helper now
   agrees with the independent reference on the PLO5 fixtures, but the current
   `native_flush_draws` mapper still refuses all PLO5 hands.
2. Implement and validate the production five-card nutness count and its
   denominator, then set an accepted time/memory budget using these measurements
   as evidence rather than as a threshold already met.
3. Verify extraction, versioned storage, migration, idempotent rebuild and
   SQLite/PostgreSQL parity, with exact source-hand drilldown and
   classified/eligible denominators for single, mixed, partial and zero-coverage
   populations. Preserve PLO4 and NLHE regressions.
4. Only then consider enabling PLO5 in one consumer at a time. PLO6 and every
   export handoff remain separate dispatches.

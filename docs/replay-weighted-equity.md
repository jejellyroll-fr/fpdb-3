# Weighted equity for replay decisions

The read-only calculation in `replay_weighted_equity.py` accepts a
`ReplayContext`, Hero's known cards and an explicit list of weighted concrete
opponent pockets. It uses the existing equity engine and its range validation.
It never reads the opponent's recorded pocket or a later board.

The caller supplies the effective call price and the eligible pot in cents.
The call price is checked against the pre-action decision and Hero's stack.
The caller must establish that one eligible pot exists. Unverified heads-up economics,
tournaments and other games are refused. Supported games
are No Limit Hold’em and Pot Limit Omaha high or Hi/Lo with four, five or six
hole cards. Rake can be
unknown. In that case the result contains equity without call EV or a
rake-adjusted threshold.

For a closing decision, incremental call EV in big blinds is
`(equity × (eligible pot + call − rake) − call) / big blind`. Earlier streets
with betting left show equity only. An all-in can close betting before the
river. The result retains normalized legal weights, blocked combination count,
model revision and engine sample information.

`AsyncReplayRange` uses the existing equity worker. Invalidate its generation
on a seek or range edit and close it with the dialog. A UI must check the
generation again on the main thread after dispatching a result. The worker's
persistence callback performs no writes.

In the Replayer, select a frame where Hero faces a call and choose **Explore
weighted range…** in the Action inspector. Enter one concrete pocket and its
relative weight per line, such as `As Kd 1` or `Qh Qc 0.5` for Hold’em.
For PLO4 enter four cards, such as `As Kd Qh Jc 1`. The PLO4 route uses
the Omaha evaluator, which requires exactly two hole cards and three board cards.
The Hi/Lo route uses eight-or-better low qualification and split-pot shares.
Cards use ranks
`23456789TJQKA` and suits `cdhs`. The input is an assumption and is never
prefilled from the opponent's recorded cards. Enter rake in cents when known.
Calculate to see legal and blocked combinations, equity, the required equity,
and the call EV when betting is closed and rake is known.

The dialog closes on a frame or hand change. Unsupported calls explain the
scope when the control is selected. The existing showdown view stays unchanged.

## PLO4 scope

The heads-up PLO4 route is limited to cash, one visible board and one eligible pot. Opponent cards are always explicit assumptions. The same blocker,
cancellation and stale-result checks apply as for Hold’em. The native evaluator
is exercised by a complete-board control and the Qt test opens the editor from
a parsed PLO4 replay. Native Hi/Lo controls cover quartering, no qualifying low and three-way play.
See the extended Omaha controls below for five- and six-card coverage.

## Multiway assumptions

Enter a separate range in each opponent tab. Legal joint assignments use the
product of the seat weights, normalized after removing known cards and
collisions between seats. The display lists each assignment and its weight.
All live seats must have a range. A short all-in that cannot contest the full
call is refused. Multiway output is a hypothetical showdown share only.
Pot prices and call EV are withheld until side-pot economics are verified.

The evaluator bounds the raw Cartesian product at 10,000 candidates and the
legal assignments at 64. On incomplete boards the sample budget must cover
every legal assignment. Larger ranges are refused with an explanation.

## Independent PLO4 flop control

`tests/test_plo4_joint_oracle_1911.py` enumerates 666 runouts for each of the
three legal assignments in the synthetic [upstream reference](https://github.com/jejellyroll-fr/poker-eval/issues/798).
The test uses its own five-card comparator and exactly two pocket cards and
three board cards. The weighted shares are 599/2664, 319/592 and 1259/5328.
It also rotates each seat through the replay adapter for every legal
assignment and compares the resulting shares with the exact reference using
40,000 iterations per seat, seeds 89–91 and an absolute tolerance of 0.015.
The replay adapter exposes Hero's share and keeps call price and EV separate.

The control passed on macOS arm64 with Python 3.11.16 and pypoker-eval 1.3.6
at `3824de2a2fb670a65bf29a560c20723cf24cb2bf`. Native UI and other operating
systems remain unverified by this test.

## Native river comparisons

The native evaluator was exercised on macOS ARM64 with pypoker-eval 1.3.6. The tests use independently known outcomes for a
ten-high straight facing a lower hand, a tied straight and a higher
straight, and for a royal flush on the board. Both cases include a blocked
holding and verify invariance under weight rescaling. The expected shares
are 40% and 50%, respectively.

~~~sh
python -m pytest -o addopts= -q tests/test_replay_weighted_equity.py
~~~

The suite passed 44 tests with the native evaluator available. Other
platforms and evaluator builds remain unverified.

## macOS ARM64 verification with pypoker-eval 1.3.7

On development `ce9dd09fcefb4d34585dd6c63e484e6a3166ccb1`, Python 3.12.14
and pypoker-eval 1.3.7 passed 51 tests with no skips. The independent river
oracle checks a win, a tie and two losses against weights 3, 5, 2 and 4.
It also checks three blocked holdings, reversed input order and rescaled
weights. The expected Hero share is `(3 + 5 / 2) / 14`.

The run covers the replay calculation and frame checks. Windows and Linux
native evaluator builds remain unverified.

~~~sh
python -m pytest -q tests/test_replay_weighted_oracle_1689.py \
  tests/test_replay_weighted_equity.py tests/test_replay_range_prefix_1689.py
~~~

## Native Replayer check for the joint flop

The Qt test imports a synthetic hand with the oracle's Hero cards and flop,
opens the range editor at a three-player call, and enters the two weighted
opponent ranges. With seed 89 and 40,000 samples, the dialog displayed 22.50%
Hero equity, three legal assignments and one conflict. The independent exact
share is 599/2664, approximately 22.48%. The test also checks that seeking
closes the frame-scoped dialog and that multiway call EV is withheld.

The native Cocoa run on macOS ARM64 with Python 3.12.14 and pypoker-eval 1.3.6
passed seven Replayer dialog tests. Windows and Linux native UI remain unverified.

~~~sh
QT_QPA_PLATFORM=cocoa python -m pytest -q \
  tests/qt/test_replay_joint_oracle_1911.py tests/qt/test_replay_range_dialog.py
~~~

[Synthetic Replayer frame](images/replay-joint-frame-1911.png) ·
[Weighted result dialog](images/replay-joint-result-1911.png)

## Linux ARM64 X11 control

`tests/qt/test_replay_synthetic_multiway_1911.py` builds its hand text in the
test. The real Replayer and pypoker-eval 1.3.6 passed on Linux ARM64 with
Qt's XCB platform under Xvfb, in a network-disabled container. The test
checks the three legal assignments, the sampled result against the exact
share, stale results after an edit, and dialog invalidation on seek.
Windows native UI remains unverified.

~~~sh
QT_QPA_PLATFORM=xcb python -m pytest -q -m qt \
  tests/qt/test_replay_synthetic_multiway_1911.py
~~~
## Five- and six-card Omaha controls

The adapter retains all hole cards for validation and blockers, then uses the
native Omaha or Omaha Hi/Lo entry point. The sized game names remain distinct
in the engine cache. The evaluator selects exactly two hole cards and three
board cards. Hi/Lo uses eight-or-better qualification.

On macOS ARM64, Python 3.12 and pypoker-eval 1.3.6, the synthetic controls
compare 192 river cases against an independent five-card evaluator across
five- and six-card high and Hi/Lo, heads-up and three-handed. Additional tests
cover quartering, no qualifying low, decisive fifth and sixth cards, and
seeded turn samples against enumerated rivers. Four synthetic imported hands
also open the actual Replayer range editor under both offscreen Qt and Cocoa.

Windows and Linux native UI and evaluator builds remain unverified. Wider
ranges, side pots, multiple boards and other game families retain their
existing restrictions.

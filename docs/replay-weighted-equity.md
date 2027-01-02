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
For PLO4 enter four cards, such as `As Kd Qh Jc 1`. For PLO5 and PLO6
enter five or six cards respectively. The Omaha route uses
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
PLO5/6 use the separate high and low best-hand evaluator with concrete pockets.
Exact enumeration is limited to 100,000 board runouts. Larger searches require
seeded sampling. Unknown extended Omaha pockets are unavailable.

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

## Variant coverage

| Variant | Players | Route |
| --- | --- | --- |
| NL Hold’em | 2–9 | Concrete weighted ranges |
| PLO4 / Omaha Hi/Lo | 2–9 | Native Omaha equity |
| PLO5 / PLO5 Hi/Lo | 2–9 | Best-hand evaluation over legal board runouts |
| PLO6 / PLO6 Hi/Lo | 2–7 | Best-hand evaluation over legal board runouts |
| Short Deck, Stud, Draw and other variants | — | Unavailable |

Player limits also depend on enough distinct cards remaining for the board and
declared dead cards. Eight PLO6 pockets and a five-card board exceed the deck,
even when the board is still to be dealt.
Multiway equity is a share of one hypothetical showdown pot. Side-pot and
multiple-board payouts remain unavailable. Stud and Draw need game-specific
public information and evaluation rules before they can be enabled.

The synthetic river controls in `tests/test_extended_omaha_joint_oracle_1911.py`
compare each seat against an independent five-card high/low evaluator, including
colliding ranges and quartered pots. Native platform certification remains
separate from these source-level controls.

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

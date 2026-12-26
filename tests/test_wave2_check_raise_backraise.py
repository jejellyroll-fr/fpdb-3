"""A check-call followed by a back-raise is one first-response opportunity."""

from tests.test_raise_eligibility import _parsed_stats


def test_check_call_then_back_raise_does_not_change_first_response():
    history = """PokerStars Game #99000000161: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Wave 2' 3-max Seat #1 is the button
Seat 1: A ($10 in chips)
Seat 2: Hero ($10 in chips)
Seat 3: B ($10 in chips)
Hero: posts small blind $0.05
B: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Hero [4c 8h]
A: raises $0.20 to $0.30
Hero: calls $0.25
B: calls $0.20
*** FLOP *** [2s 7d 9c]
Hero: checks
B: checks
A: bets $0.40
Hero: calls $0.40
B: raises $0.80 to $1.20
A: calls $0.80
Hero: raises $1.60 to $2.80
B: folds
A: folds
Uncalled bet ($1.60) returned to Hero
Hero collected $3.90 from pot
*** SUMMARY ***
Total pot $3.90 | Rake $0
Seat 1: A folded on the Flop
Seat 2: Hero collected ($3.90)
Seat 3: B folded on the Flop
"""
    _, stats = _parsed_stats(history)
    hero = stats.handsplayers["Hero"]
    assert hero["street1CheckRaiseChanceV2"] is True
    assert hero["street1CheckRaiseDoneV2"] is False
    assert hero["street1CheckCallRaiseChance"] is True

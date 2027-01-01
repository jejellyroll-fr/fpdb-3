"""Explicit pot-limit policy checks on parsed synthetic Omaha histories."""

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.raise_eligibility import PotLimitPolicy, hand_decision_timeline
from tests.test_raise_eligibility import _Config

POLICY = PotLimitPolicy("synthetic-standard-pot", "1", "labelled synthetic fixture")


def _hand(case, street=1, hero_stack="20.00"):
    active_stack = "1.20" if case == "all_in" else "20.00"
    response = {
        "fold": "Active: folds\nHero: calls $0.90",
        "call": "Active: calls $0.90\nHero: calls $0.90",
        "all_in": "Active: calls $0.90 and is all-in\nHero: calls $0.90",
        "raise": "Active: calls $0.90\nHero: raises $1.10 to $2.00\nActive: folds",
        "oversize": "Active: calls $0.90\nHero: raises $4.10 to $5.00\nActive: folds",
        "short_raise": "Active: calls $0.90\nHero: raises $0.20 to $1.10 and is all-in\nActive: folds",
        "intervening": "Active: raises $1.10 to $2.00\nHero: calls $2.00",
    }[case]
    history = f"""PokerStars Hand #990000160501: Omaha Pot Limit ($0.05/$0.10 USD) - 2026/12/22 20:00:00 UTC
Table 'Pot limit rights' 3-max Seat #1 is the button
Seat 1: Active (${active_stack} in chips)
Seat 2: Hero (${hero_stack} in chips)
Seat 3: Short ($1.20 in chips)
Hero: posts small blind $0.05
Short: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Hero [As Ks 8c 7d]
Active: raises $0.20 to $0.30
Hero: calls $0.25
Short: calls $0.20
*** FLOP *** [2c 4d 9h]
Hero: checks
Short: bets $0.90 and is all-in
{response}
*** SUMMARY ***
Total pot $3.60 | Rake $0
Seat 1: Active
Seat 2: Hero
Seat 3: Short
"""
    if street > 1:
        prior = "*** FLOP *** [2c 4d 9h]\nHero: checks\nShort: checks\nActive: checks\n"
        if street == 3:
            prior += "*** TURN *** [2c 4d 9h] [Jh]\nHero: checks\nShort: checks\nActive: checks\n"
        heading = "*** TURN *** [2c 4d 9h] [Jh]" if street == 2 else "*** RIVER *** [2c 4d 9h Jh] [Qs]"
        history = history.replace("*** FLOP *** [2c 4d 9h]", prior + heading)
    parser = PokerStars(config=_Config())
    parser.obs = history
    parser.index = 0
    parser.readFile = lambda: True
    return parser.processHand(parser.allHandsAsList()[0])


@pytest.mark.parametrize("street", [1, 2, 3])
@pytest.mark.parametrize("case,expected", [
    ("fold", (False, False)), ("call", (True, False)),
    ("all_in", (False, False)), ("raise", (True, True)), ("intervening", (False, False)),
])
def test_explicit_plo_policy_classifies_first_response(case, expected, street):
    hand = _hand(case, street)
    assert hand_decision_timeline(hand).decisions is None
    timeline = hand_decision_timeline(hand, pot_limit_policy=POLICY)
    assert timeline.decisions is not None, timeline.unsupported_reason
    stats = DerivedStats()
    stats.handsplayers = {player[1]: {} for player in hand.players}
    stats.calcCheckCallRaise(hand, pot_limit_policy=POLICY)
    hero = stats.handsplayers["Hero"]
    assert (hero[f"street{street}CheckRaiseChanceV2"], hero[f"street{street}CheckRaiseDoneV2"]) == expected
    default = DerivedStats()
    default.handsplayers = {player[1]: {} for player in hand.players}
    default.calcCheckCallRaise(hand)
    # An intervening raise excludes this response by sequence alone.
    # Direct responses still require certified pot-limit rights.
    default_expected = False if case == "intervening" else None
    assert default.handsplayers["Hero"][f"street{street}CheckRaiseChanceV2"] is default_expected
    assert default.handsplayers["Hero"][f"street{street}CheckRaiseDoneV2"] is default_expected
    assert hero.get(f"street{street}CheckCallDone") == default.handsplayers["Hero"].get(f"street{street}CheckCallDone")


def test_over_pot_raise_cannot_certify_any_decisions():
    hand = _hand("oversize")
    timeline = hand_decision_timeline(hand, pot_limit_policy=POLICY)
    assert timeline.decisions is None
    stats = DerivedStats()
    stats.handsplayers = {player[1]: {} for player in hand.players}
    stats.calcCheckCallRaise(hand, pot_limit_policy=POLICY)
    assert stats.handsplayers["Hero"]["street1CheckRaiseChanceV2"] is None
    assert stats.handsplayers["Hero"]["street1CheckRaiseDoneV2"] is None


@pytest.mark.parametrize("amount", ["0", "0.89", "0.91"])
def test_inconsistent_call_cannot_certify_a_decision(amount):
    from decimal import Decimal

    hand = _hand("call")
    actions = hand.actions["FLOP"]
    index = next(i for i, action in enumerate(actions) if action[0:2] == ("Active", "calls"))
    actions[index] = (*actions[index][:2], Decimal(amount), *actions[index][3:])
    assert hand_decision_timeline(hand, pot_limit_policy=POLICY).decisions is None


def test_check_facing_a_wager_cannot_certify_a_decision():
    hand = _hand("call")
    actions = hand.actions["FLOP"]
    index = next(i for i, action in enumerate(actions) if action[0:2] == ("Active", "calls"))
    actions[index] = ("Active", "checks")
    assert hand_decision_timeline(hand, pot_limit_policy=POLICY).decisions is None


def test_pot_bound_and_actor_stack_are_available_before_response():
    from decimal import Decimal as D

    timeline = hand_decision_timeline(_hand("call"), pot_limit_policy=POLICY)
    assert timeline.decisions is not None
    hero = timeline.decisions["FLOP", 3]
    assert hero.to_call == D("0.90")
    assert hero.pot_before == D("2.70")
    assert hero.minimum_full_raise_to == D("1.80")
    assert hero.maximum_raise_to == D("4.50")
    assert hero.permits_raise_to(D("4.50")) is True
    assert hero.permits_raise_to(D("4.51")) is False
    assert hero.rule_provenance == "synthetic-standard-pot:1 (labelled synthetic fixture)"


@pytest.mark.parametrize("case,stack,expected", [
    ("call", "1.20", (False, False)), ("short_raise", "1.40", (True, True)),
])
def test_exact_call_and_short_all_in_are_distinct(case, stack, expected):
    hand = _hand(case, hero_stack=stack)
    stats = DerivedStats()
    stats.handsplayers = {player[1]: {} for player in hand.players}
    stats.calcCheckCallRaise(hand, pot_limit_policy=POLICY)
    hero = stats.handsplayers["Hero"]
    assert (hero["street1CheckRaiseChanceV2"], hero["street1CheckRaiseDoneV2"]) == expected

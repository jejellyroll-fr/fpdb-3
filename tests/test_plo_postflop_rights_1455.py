"""Opt-in PLO4 re-raise rights on synthetic parsed histories."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.raise_eligibility import PotLimitPolicy, hand_decision_timeline
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_postflop_raises import _hand

POLICY = PotLimitPolicy("synthetic-standard-pot", "1", "labelled synthetic fixture")


def _plo(history):
    return history.replace("Hold'em No Limit", "Omaha Pot Limit").replace(
        "Dealt to Btn [4c 8h]", "Dealt to Btn [4c 8h Ac Kd]"
    )


def _with_policy_stats(hand, parsed):
    # Recalculate from a clean accumulator. Unknown default results are sticky.
    stats = DerivedStats()
    stats.handsplayers = {player[1]: {} for player in hand.players}
    stats.situations = parsed.situations
    return stats


@pytest.mark.parametrize(("street", "number"), [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
@pytest.mark.parametrize(("stack", "eligible"), [("1.50", False), ("10", True)])
def test_plo_three_bet_requires_live_responder(street, number, stack, eligible):
    hand, stats = _parsed_stats(_plo(_hand(street=street, small_stack=stack)))
    assert hand_decision_timeline(hand).decisions is None
    assert stats.handsplayers["Btn"][f"street{number}_3BChance"] is None
    stats = _with_policy_stats(hand, stats)
    stats.calc3BetPostflop(hand, pot_limit_policy=POLICY)
    btn = stats.handsplayers["Btn"]
    assert btn[f"street{number}_3BChance"] is eligible
    assert not btn[f"street{number}_3BDone"]


@pytest.mark.parametrize(("street", "number"), [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
@pytest.mark.parametrize(("stack", "eligible"), [("2.30", False), ("10", True)])
def test_plo_four_bet_requires_live_responder(street, number, stack, eligible):
    suffix = " and is all-in" if not eligible else ""
    line = (
        "Small: checks\nBig: checks\nBtn: bets $0.40\n"
        "Small: raises $0.80 to $1.20\nBig: folds\n"
        f"Btn: raises $0.80 to $2.00{suffix}\nSmall: folds\n"
        "Uncalled bet ($0.80) returned to Btn\nBtn collected $3.30 from pot"
    )
    history = _hand(street=street, line=line, total="3.30", winner="Btn").replace(
        "Seat 1: Btn ($10", f"Seat 1: Btn (${stack}"
    )
    hand, stats = _parsed_stats(_plo(history))
    assert stats.handsplayers["Small"][f"street{number}_4BChance"] is None
    stats = _with_policy_stats(hand, stats)
    stats.calc3BetPostflop(hand, pot_limit_policy=POLICY)
    stats.calc4BetPostflop(hand, pot_limit_policy=POLICY)
    small = stats.handsplayers["Small"]
    assert small[f"street{number}_4BChance"] is eligible
    assert not small[f"street{number}_4BDone"]
    assert small[f"street{number}_FoldTo3BDone"]


def test_future_board_does_not_change_flop_rights():
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: folds
Btn: calls $0.80
*** TURN *** [2s 7d 9c] [Jh]
Small: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Btn: checks
Btn collected $3.70 from pot"""
    history = _plo(_hand(line=line, total="3.70", winner="Btn"))
    changed = history.replace("[Jh]", "[Td]").replace("9c Jh", "9c Td").replace("[Qs]", "[6h]")
    results = []
    for source in (history, changed):
        hand, parsed = _parsed_stats(source)
        stats = _with_policy_stats(hand, parsed)
        stats.calc3BetPostflop(hand, pot_limit_policy=POLICY)
        stats.calc4BetPostflop(hand, pot_limit_policy=POLICY)
        results.append({
            player: {key: value for key, value in values.items() if key.startswith("street1_")}
            for player, values in stats.handsplayers.items()
        })
    assert results[0] == results[1]
    assert results[0]["Btn"]["street1_3BChance"] is True


def test_future_river_does_not_change_turn_rights():
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: folds
Btn: calls $0.80
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Btn: checks
Btn collected $3.70 from pot"""
    history = _plo(_hand(street="TURN", line=line, total="3.70", winner="Btn"))
    changed = history.replace("[Qs]", "[6h]")
    results = []
    for source in (history, changed):
        hand, parsed = _parsed_stats(source)
        stats = _with_policy_stats(hand, parsed)
        stats.calc3BetPostflop(hand, pot_limit_policy=POLICY)
        stats.calc4BetPostflop(hand, pot_limit_policy=POLICY)
        results.append({
            player: {key: value for key, value in values.items() if key.startswith("street2_")}
            for player, values in stats.handsplayers.items()
        })
    assert results[0] == results[1]
    assert results[0]["Btn"]["street2_3BChance"] is True


@pytest.mark.parametrize(("street", "number"), [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
@pytest.mark.parametrize(("stack", "can_raise"), [("2.10", False), ("2.30", False), ("10", True)])
def test_plo_cold_caller_stack_after_four_bet(street, number, stack, can_raise):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: raises $0.80 to $2.00
Big: calls $0.80
Small: calls $0.80
Btn collected $6.90 from pot"""
    history = _hand(street=street, line=line, total="6.90", winner="Btn").replace(
        "Seat 3: Big ($10", f"Seat 3: Big (${stack}"
    )
    if stack == "2.10":
        history = history.replace("Big: calls $0.80", "Big: calls $0.60 and is all-in").replace("$6.90", "$6.70")
    elif stack == "2.30":
        history = history.replace("Big: calls $0.80", "Big: calls $0.80 and is all-in")
    hand, parsed = _parsed_stats(_plo(history))
    decisions = hand_decision_timeline(hand, pot_limit_policy=POLICY).decisions
    indices = [i for i, row in enumerate(hand.actions[street]) if row[:2] == ("Big", "calls")]
    caller = decisions[(street, indices[1])]
    assert caller.to_call == Decimal("0.80")
    assert caller.remaining_stack == Decimal(stack) - Decimal("1.50")
    assert caller.can_call and caller.can_raise is can_raise
    assert caller.responders == ("Btn", "Small")
    stats = _with_policy_stats(hand, parsed)
    stats.calc3BetPostflop(hand, pot_limit_policy=POLICY)
    stats.calc4BetPostflop(hand, pot_limit_policy=POLICY)
    assert bool(stats.handsplayers["Big"][f"street{number}_4BChance"]) is can_raise
    assert not stats.handsplayers["Big"][f"street{number}_4BDone"]


@pytest.mark.parametrize(("street", "number"), [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
def test_plo_later_fold_does_not_count_as_fold_to_earlier_raise(street, number):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: raises $0.80 to $2.00
Small: calls $0.80
Big: raises $0.80 to $2.80
Btn: raises $0.80 to $3.60
Small: calls $1.60
Big: raises $0.80 to $4.40
Btn: folds
Small: folds
Uncalled bet ($0.80) returned to Big
Big collected $11.70 from pot"""
    hand, parsed = _parsed_stats(_plo(_hand(street=street, line=line, total="11.70", winner="Big")))
    assert hand_decision_timeline(hand, pot_limit_policy=POLICY).decisions is not None
    stats = _with_policy_stats(hand, parsed)
    stats.calc3BetPostflop(hand, pot_limit_policy=POLICY)
    stats.calc4BetPostflop(hand, pot_limit_policy=POLICY)
    for player, response in (("Small", "FoldTo3B"), ("Btn", "FoldTo4B")):
        values = stats.handsplayers[player]
        assert values[f"street{number}_{response}Chance"]
        assert not values[f"street{number}_{response}Done"]

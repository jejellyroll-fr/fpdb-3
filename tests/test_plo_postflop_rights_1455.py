"""Opt-in PLO4 re-raise rights on synthetic parsed histories."""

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
